"""Data-quality exceptions of an SBA FOIA release: one central classifier for the dashboard and the workbook.

Approved rule (D2): original SBA records stay in the financial population and in every status-based calculation.
Exceptions are CLASSIFIED and DISCLOSED only - no date is corrected, no field is overwritten, no loan is removed. Every
value reported here is the published text of the source file, with its file name and CSV line number.

Population: the eligible loans of the release (source_data.exclusion_reason: LoanStatus present and not CANCLD,
FirstDisbursementDate present), i.e. the population behind PerformanceSummary K:W. Undisbursed and cancelled loans are
population exclusions (reported with the existing exclusion counts), not data-quality exceptions.

A loan can fall in more than one category: FLAGS (category memberships), UNIQUE LOANS and their ORIGINAL AMOUNT
(GrossApproval, counted once per loan) are always reported separately.

Release comparison: SBA FOIA publishes no loan identifier. Aggregate counts are compared between releases; individual
loans are only *candidate-matched* on approval-time fields, and a match is never reported as a confirmed correction.
"""
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

import config as C
from source_data import _files_signature, _reader, exclusion_reason, norm_id, parse_date, sha256, source_files

DQ_VERSION = ("dq-1.2 (categories A-G; 1.1: loan-age status of active loans: valid, after the reporting date, missing, "
              "invalid; 1.2: D and E excluded from every analysis, F-006)")
CACHE_VERSION = 5          # 3: earliest ApprovalDate (Step 4); 4: undisbursed approvals (Step 5 disclosure); 5: F-006
# code, short title, rule, reporting impact today, treatment (approved D2: classify and disclose; never correct)
CATEGORIES = [
    ("A", "Disbursed after the reporting date", "FirstDisbursementDate later than the release AsOfDate",
     "Not placed in any vintage or period: shown in the Date exceptions row (dashboard and workbook); excluded from the "
     "average loan age (no valid age); reconciled on the Validation sheet (F5)",
     "Kept in loan counts, original amounts and status-based rates with its published date"),
    ("B", "Disbursed before approval", "FirstDisbursementDate earlier than ApprovalDate",
     "Vintage year (year of first disbursement) can precede the approval year", "Kept; disclosed"),
    ("C", "Charged off after the reporting date", "ChargeOffDate later than the release AsOfDate",
     "Not placed in a charge-off year: shown in the Date exceptions row / column of event views and grids; default "
     "rates are status-based and unaffected", "Kept in status-based rates; disclosed"),
    ("D", "Charged off before disbursement", "ChargeOffDate earlier than FirstDisbursementDate",
     "Excluded from every analysis, lender and SBA benchmark alike (client decision 15 December 2026, F-006)",
     "Excluded from every analysis; counted and disclosed here"),
    ("E", "Paid in full before disbursement", "PaidInFullDate earlier than FirstDisbursementDate",
     "Excluded from every analysis, lender and SBA benchmark alike (client decision 15 December 2026, F-006)",
     "Excluded from every analysis; counted and disclosed here"),
    ("F", "Charged-off status without ChargeOffDate", "Status group CHGOFF (template Lookup) and no ChargeOffDate",
     "Bank (status-based) counts the loan as defaulted; the SBA benchmark (date-based) counts it as outstanding; "
     "undated in charge-off event views", "Both FalconBridge definitions unchanged; disclosed"),
    ("G", "PaidInFullDate on an active loan", "Status group EXEMPT (active) and a PaidInFullDate",
     "Bank counts the loan as outstanding; the SBA benchmark does not", "Both FalconBridge definitions unchanged; disclosed"),
]
CODES = [c[0] for c in CATEGORIES]
TITLES = {c[0]: c[1] for c in CATEGORIES}
EVIDENCE_FIELDS = ("ApprovalDate", "ApprovalFiscalYear", "FirstDisbursementDate", "LoanStatus", "PaidInFullDate",
                   "ChargeOffDate", "GrossApproval", "SBAGuaranteedApproval", "GrossChargeOffAmount")
# fields of webapp.lending_activity.loan_ref (same algorithm below; parity enforced by tests/test_data_quality.py)
REF_FIELDS = ("AsOfDate", "ApprovalDate", "FirstDisbursementDate", "GrossApproval", "SBAGuaranteedApproval", "NaicsCode",
              "BorrZip", "BorrCity", "TermInMonths", "LoanStatus", "LocationID", "BorrName", "BorrStreet")
# approval-time fields used only for CANDIDATE matching across releases (amounts compared as numbers)
MATCH_FIELDS = ("LocationID", "ApprovalDate", "GrossApproval", "SBAGuaranteedApproval", "TermInMonths", "BorrName",
                "BorrStreet", "BorrCity", "BorrZip")


def _date(text):
    t = (text or "").strip()
    return parse_date(t) if t else None


def loan_ref(r):
    key = "|".join(r.get(k, "") for k in REF_FIELDS)
    return "L-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:10]


def match_key(r):
    def n(k):
        v = (r.get(k) or "").strip()
        if k in ("GrossApproval", "SBAGuaranteedApproval", "TermInMonths", "LocationID"):
            try:
                return repr(float(v))
            except ValueError:
                return v
        return v.casefold()
    return hashlib.sha256("\x1f".join(n(k) for k in MATCH_FIELDS).encode("utf-8")).hexdigest()[:24]


def classify(r, status_map, as_of):
    """Exception categories of one ELIGIBLE loan row (dict of published text values)."""
    group = status_map[r[C.F_LOAN_STATUS].strip()]
    fd, ad = _date(r[C.F_FIRST_DISBURSEMENT]), _date(r.get("ApprovalDate"))
    co, pif = _date(r.get("ChargeOffDate")), _date(r.get("PaidInFullDate"))
    out = []
    if fd > as_of:
        out.append("A")
    if ad and fd < ad:
        out.append("B")
    if co and co > as_of:
        out.append("C")
    if co and co < fd:
        out.append("D")
    if pif and pif < fd:
        out.append("E")
    if group == "CHGOFF" and co is None:
        out.append("F")
    if group == "EXEMPT" and pif is not None:
        out.append("G")
    return out


def classification(r, status_map):
    """(status-defaulted, date-defaulted, status-outstanding, date-outstanding) of one eligible loan: the bank's
    status-based definitions (template Lookup) and the benchmark's date-based ones (Orig_v2), both unchanged."""
    group = status_map[r[C.F_LOAN_STATUS].strip()]
    co, pif = bool((r.get("ChargeOffDate") or "").strip()), bool((r.get("PaidInFullDate") or "").strip())
    return group == "CHGOFF", co, group == "EXEMPT", (not co and not pif)


def _num(t):
    t = (t or "").strip()
    return float(t) if t else 0.0


def _fy2000(r):
    v = (r.get(C.F_APPROVAL_FY) or "").strip()
    return bool(v) and float(v) >= C.BENCHMARK_FIRST_FY


def _cls_counter():
    return {"loans": 0, "orig": 0.0, "status_defaulted": 0, "status_defaulted_orig": 0.0, "date_defaulted": 0,
            "date_defaulted_orig": 0.0, "default_discrepancy": 0, "default_discrepancy_orig": 0.0,
            "outstanding_discrepancy": 0, "any_discrepancy": 0, "any_discrepancy_orig": 0.0}


def _cls_add(acc, r, status_map):
    s_def, d_def, s_out, d_out = classification(r, status_map)
    g = _num(r.get("GrossApproval"))
    acc["loans"] += 1
    acc["orig"] += g
    if s_def:
        acc["status_defaulted"] += 1
        acc["status_defaulted_orig"] += g
    if d_def:
        acc["date_defaulted"] += 1
        acc["date_defaulted_orig"] += g
    if s_def != d_def:
        acc["default_discrepancy"] += 1
        acc["default_discrepancy_orig"] += g
    if s_out != d_out:
        acc["outstanding_discrepancy"] += 1
    if s_def != d_def or s_out != d_out:
        acc["any_discrepancy"] += 1
        acc["any_discrepancy_orig"] += g


def _finish_cls(acc):
    a = dict(acc)
    a["status_cum_def"] = a["status_defaulted_orig"] / a["orig"] if a["orig"] else None
    a["date_cum_def"] = a["date_defaulted_orig"] / a["orig"] if a["orig"] else None
    return a


def summarize(loans):
    """Flags, unique loans and original amount per category and overall, and the overlapping combinations."""
    cats = {c: {"flags": 0, "loans": 0, "orig": 0.0} for c in CODES}
    combos = Counter()
    for x in loans:
        for c in x["categories"]:
            cats[c]["flags"] += 1
            cats[c]["loans"] += 1            # a loan is flagged at most once per category
            cats[c]["orig"] += x["orig"]
        if len(x["categories"]) > 1:
            combos[" + ".join(x["categories"])] += 1
    return {"categories": cats, "flags": sum(len(x["categories"]) for x in loans), "unique_loans": len(loans),
            "unique_orig": sum(x["orig"] for x in loans),
            "loans_in_several_categories": sum(1 for x in loans if len(x["categories"]) > 1),
            "overlaps": [{"categories": k, "loans": v} for k, v in sorted(combos.items())]}


def release_exceptions(folder, as_of, status_map, progress=print):
    """Release-wide exceptions (loan level, with provenance) and classification discrepancy counts.
    Cached in output/.cache keyed by the source-file signature and CACHE_VERSION / DQ_VERSION."""
    files = source_files(folder)
    sig = [str(Path(folder).resolve())] + _files_signature(files)
    cache = C.CACHE_DIR / f"data_quality_{Path(folder).name}.json"
    if cache.exists():
        data = json.loads(cache.read_text())
        if data.get("signature") == sig and data.get("version") == CACHE_VERSION and data.get("dq_version") == DQ_VERSION:
            return data
    progress("Classifying data-quality exceptions in the release (first run per release)...")
    loans, eligible = [], {"all": 0, "fy2000": 0}
    earliest = None
    undisbursed = []          # approved, not cancelled, no FirstDisbursementDate: outside the population (disclosure)
    cls = {"all": _cls_counter(), "fy2000": _cls_counter()}
    for path in files:
        f, rd, h = _reader(path)
        with f:
            for line, vals in enumerate(rd, start=2):
                r = dict(zip(h, vals))
                # status / disbursement rule only (no dates): the loans excluded by F-006 (categories D and E) stay in
                # this classification, so that they are counted and disclosed
                why = exclusion_reason(r[C.F_LOAN_STATUS], r[C.F_FIRST_DISBURSEMENT])
                if why == "blank FirstDisbursementDate":
                    undisbursed.append({"bank_name": r[C.F_BANK_NAME], "bank_state": r[C.F_BANK_STATE],
                                        "cert": norm_id(r[C.F_FDIC_CERT]), "location_id": norm_id(r[C.F_LOCATION_ID]),
                                        "approval_date": (r.get("ApprovalDate") or "").strip()[:10],
                                        "status": r[C.F_LOAN_STATUS].strip(), "orig": _num(r.get("GrossApproval"))})
                if why is not None:
                    continue
                fy = _fy2000(r)
                ad = _date(r.get("ApprovalDate")) if (r.get("ApprovalDate") or "").strip() else None
                if ad and (earliest is None or ad < earliest):
                    earliest = ad
                eligible["all"] += 1
                eligible["fy2000"] += fy
                _cls_add(cls["all"], r, status_map)
                if fy:
                    _cls_add(cls["fy2000"], r, status_map)
                cats = classify(r, status_map, as_of)
                if cats:
                    loans.append({"ref": loan_ref(r), "match_key": match_key(r), "file": path.name, "line": line,
                                  "bank_name": r[C.F_BANK_NAME], "bank_state": r[C.F_BANK_STATE],
                                  "cert": norm_id(r[C.F_FDIC_CERT]), "location_id": norm_id(r[C.F_LOCATION_ID]),
                                  "fy2000": fy, "categories": cats, "orig": _num(r.get("GrossApproval")),
                                  "published": {k: r.get(k, "") for k in EVIDENCE_FIELDS}})
    data = {"version": CACHE_VERSION, "dq_version": DQ_VERSION, "signature": sig, "as_of": as_of.isoformat(),
            "release": Path(folder).name,
            "files": [{"name": p.name, "bytes": p.stat().st_size, "sha256": sha256(p)} for p in files],
            "eligible": eligible, "classification": {k: _finish_cls(v) for k, v in cls.items()}, "loans": loans,
            "earliest_approval": earliest.isoformat() if earliest else None, "undisbursed": undisbursed}
    C.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(data))
    return data


def lender_loans(rel, selection):
    """The release's exception loans that belong to the selected lender (same identity rule as extract_bank:
    exact BankName and BankState, restricted to the resolved FDIC certificate and LocationIDs)."""
    cert = norm_id(selection["cert"]) if selection.get("cert") else None
    locs = {norm_id(x) for x in selection.get("location_ids") or []} or None
    return [x for x in rel["loans"] if x["bank_name"] == selection["bank_name"] and x["bank_state"] == selection["bank_state"]
            and (cert is None or x["cert"] == cert) and (locs is None or x["location_id"] in locs)]


def lender_classification(rows, status_map):
    out = {"all": _cls_counter(), "fy2000": _cls_counter()}
    for r in rows:
        _cls_add(out["all"], r, status_map)
        if _fy2000(r):
            _cls_add(out["fy2000"], r, status_map)
    return {k: _finish_cls(v) for k, v in out.items()}


def compare_releases(prev_folder, prev_rel, cur_folder, cur_rel, progress=print):
    """Aggregate change by category between two releases, and CANDIDATE loan matches on approval-time fields.
    A candidate match requires the key to be unique among ALL records of both releases; it is never a confirmed
    identity (FOIA has no loan number), so a loan that is no longer flagged is reported as 'not flagged in the later
    release', never as 'resolved'. Cached in output/.cache."""
    sig = [prev_rel["signature"], cur_rel["signature"]]
    cache = C.CACHE_DIR / f"data_quality_compare_{prev_rel['release']}_{cur_rel['release']}.json"
    if cache.exists():
        data = json.loads(cache.read_text())
        if data.get("signature") == sig and data.get("version") == CACHE_VERSION and data.get("dq_version") == DQ_VERSION:
            return data
    progress("Comparing data-quality exceptions between releases (first run per pair)...")
    wanted = {x["match_key"] for x in prev_rel["loans"]} | {x["match_key"] for x in cur_rel["loans"]}
    counts = {}
    for name, folder in (("prev", prev_folder), ("cur", cur_folder)):
        cnt, idx = Counter(), {}
        for path in source_files(folder):
            f, rd, h = _reader(path)
            with f:
                for vals in rd:
                    k = match_key(dict(zip(h, vals)))
                    if k in wanted:
                        cnt[k] += 1
        counts[name] = cnt
    unique = {k for k in wanted if counts["prev"][k] == 1 and counts["cur"][k] == 1}
    cur_by_key = {x["match_key"]: x for x in cur_rel["loans"]}
    prev_by_key = {x["match_key"]: x for x in prev_rel["loans"]}
    per_cat = {}
    for c in CODES:
        p = [x for x in prev_rel["loans"] if c in x["categories"]]
        q = [x for x in cur_rel["loans"] if c in x["categories"]]
        p_m = [x for x in p if x["match_key"] in unique]
        q_m = [x for x in q if x["match_key"] in unique]
        per_cat[c] = {"prev_loans": len(p), "cur_loans": len(q), "change": len(q) - len(p),
                      "prev_candidate_matched": len(p_m),
                      "prev_still_flagged": sum(1 for x in p_m if x["match_key"] in cur_by_key and c in cur_by_key[x["match_key"]]["categories"]),
                      "prev_not_flagged_later": sum(1 for x in p_m if not (x["match_key"] in cur_by_key and c in cur_by_key[x["match_key"]]["categories"])),
                      "prev_no_reliable_match": len(p) - len(p_m),
                      "cur_newly_flagged_matched": sum(1 for x in q_m if not (x["match_key"] in prev_by_key and c in prev_by_key[x["match_key"]]["categories"])),
                      "cur_no_reliable_match": len(q) - len(q_m)}
    data = {"version": CACHE_VERSION, "dq_version": DQ_VERSION, "signature": sig, "previous": prev_rel["release"],
            "current": cur_rel["release"], "categories": per_cat,
            "basis": "candidate matching on " + ", ".join(MATCH_FIELDS) + "; key unique among all records of both releases"}
    C.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(data))
    return data


def effect(categories):
    """How the loan is treated in this analysis (F1, F2, F4; F-006)."""
    if {"D", "E"} & set(categories):
        return ("Excluded from every analysis, lender and SBA benchmark alike: paid in full or charged off before its "
                "first disbursement (client decision 15 December 2026).")
    parts = ["Kept in loan counts, original amounts and status-based rates, with its published dates"]
    if "A" in categories:
        parts.append("placed in the Date exceptions row, not a vintage or period; if active, excluded from the average "
                     "loan age (no valid age)")
    if "C" in categories:
        parts.append("charge-off placed in the Date exceptions row / column, not a charge-off year")
    if "F" in categories:
        parts.append("defaulted for the bank (status), outstanding for the SBA benchmark (dates)")
    if "G" in categories:
        parts.append("outstanding for the bank (status), not outstanding for the SBA benchmark (dates)")
    if "B" in categories:
        parts.append("event dates out of order are shown as published")
    return "; ".join(parts) + "."


def section(rel, selection, lender_rows, status_map, comparison=None, horizon=None, selected_rows=None):
    """The data-quality section of one analysis: release-wide, lender-specific and selected-population scopes kept
    apart. The selected population is the lender's loans in the analysis horizon (approval-date window); for Full
    history it equals the lender's loans."""
    mine = lender_loans(rel, selection)
    hz = horizon or {"filter": False, "label": "Full available history", "description": "Full available history"}
    if hz["filter"]:
        lo, hi = hz["start"], hz["end"]
        chosen = [x for x in mine if lo <= x["published"]["ApprovalDate"][:10] <= hi]
    else:
        chosen = mine
    selected_rows = lender_rows if selected_rows is None else selected_rows
    horizon_label = hz["description"]
    lender_cls = lender_classification(lender_rows, status_map)
    from validation import AGE_FUTURE, AGE_INVALID, AGE_MISSING, AGE_VALID, age_status
    as_of = _date(rel["as_of"])
    active = [r for r in lender_rows if status_map[r[C.F_LOAN_STATUS].strip()] == "EXEMPT"]
    st = [age_status(r, as_of) for r in active]
    loan_age = {"active_loans": len(active), "valid": sum(1 for s_, _ in st if s_ == AGE_VALID),
                "valid_zero_months": sum(1 for s_, m in st if s_ == AGE_VALID and m == 0),
                "excluded": {k: sum(1 for s_, _ in st if s_ == k) for k in (AGE_FUTURE, AGE_MISSING, AGE_INVALID)},
                "rule": "Average loan age uses active loans with a valid age only (FirstDisbursementDate on or before "
                        "the AsOfDate; 0 months is valid). Loans disbursed after the AsOfDate, or with a missing or "
                        "invalid date, are excluded from the average and counted here; it is n/a when none is valid."}
    evidence = [{"ref": x["ref"], "source": f"{x['file']} line {x['line']}", "file": x["file"], "line": x["line"],
                 "categories": x["categories"], "fy2000": x["fy2000"], "orig": x["orig"],
                 "published": x["published"], "effect": effect(x["categories"])}
                for x in sorted(mine, key=lambda x: (x["categories"], x["published"]["FirstDisbursementDate"], x["line"]))]
    return {"version": DQ_VERSION, "release": rel["release"], "as_of": rel["as_of"], "files": rel["files"],
            "categories": [{"code": c[0], "title": c[1], "rule": c[2], "impact": c[3], "treatment": c[4]} for c in CATEGORIES],
            "scopes": {
                "release": {"label": f"Every eligible loan in the {rel['as_of']} release",
                            "eligible": rel["eligible"]["all"], **summarize(rel["loans"])},
                "lender": {"label": f"Every eligible loan of {selection['bank_name']}, {selection['bank_state']}",
                           "eligible": len(lender_rows), **summarize(mine)},
                "selected": {"label": f"This lender, analysis horizon - {horizon_label}",
                             "horizon": horizon_label, "same_as_lender": not hz["filter"],
                             "eligible": len(selected_rows), **summarize(chosen)}},
            "classification": {"release": rel["classification"], "lender": lender_cls}, "loan_age": loan_age,
            "evidence": evidence, "comparison": comparison}


# ---------------------------------------------------------------- workbook sheet
SHEET = "Data_Quality_Exceptions"


def write_sheet(wb, sec):
    """Data_Quality_Exceptions: the same content as the dashboard panel (values, not formulas): scopes, categories,
    overlaps, classification discrepancies, release comparison and the lender's loans with their published values."""
    from openpyxl.styles import Font
    ws = wb.create_sheet(SHEET)
    bold = Font(bold=True)
    row = [1]

    def put(*vals, b=False):
        for c, v in enumerate(vals, start=1):
            cell = ws.cell(row[0], c, v)
            if isinstance(v, str):
                cell.data_type = "s"                    # published text, never read as a formula
            if b:
                cell.font = bold
        row[0] += 1

    def gap():
        row[0] += 1

    put(f"Data quality exceptions - SBA FOIA release as of {sec['as_of']} ({sec['version']})", b=True)
    put("Classification and disclosure only (approved D2): no source record is corrected, overwritten or removed; "
        "every value below is the published text of the source file. Flags (category memberships), unique loans and "
        "their original amount (GrossApproval, counted once per loan) are reported separately.")
    gap()
    put("Scope", "Population", "Eligible loans", "Exception flags", "Unique loans with an exception",
        "Original amount of those loans ($)", "Loans in more than one category", b=True)
    for k in ("release", "lender", "selected"):
        s = sec["scopes"][k]
        put({"release": "Release-wide", "lender": "This lender", "selected": "Selected analysis population"}[k],
            s["label"], s["eligible"], s["flags"], s["unique_loans"], s["unique_orig"], s["loans_in_several_categories"])
    gap()
    put("Category", "Rule", "Release-wide loans", "Release-wide original amount ($)", "This lender: loans",
        "This lender: original amount ($)", "Reporting impact", "Treatment", b=True)
    for c in sec["categories"]:
        r_, l_ = sec["scopes"]["release"]["categories"][c["code"]], sec["scopes"]["lender"]["categories"][c["code"]]
        put(f"{c['code']}. {c['title']}", c["rule"], r_["loans"], r_["orig"], l_["loans"], l_["orig"], c["impact"],
            c["treatment"])
    for k, name in (("release", "Release-wide"), ("lender", "This lender")):
        ov = sec["scopes"][k]["overlaps"]
        put(f"{name}: loans in more than one category",
            "; ".join(f"{o['categories']}: {o['loans']}" for o in ov) or "none")
    gap()
    put("Default and outstanding classification (bank status-based vs SBA benchmark date-based; both unchanged)", b=True)
    put("% Cum. Defaulted is AMOUNT-based: original GrossApproval of defaulted loans / original GrossApproval of all loans.")
    put("Scope", "Loans", "Defaulted by status (bank)", "Defaulted by date (benchmark)",
        "Default classification discrepancies", "Default or outstanding classification discrepancies",
        "% Cum. Defaulted, status rule", "% Cum. Defaulted, date rule", b=True)
    for k, name in (("release", "Release-wide"), ("lender", "This lender")):
        for basis, bl in (("fy2000", "approved FY2000 onward (benchmark basis)"), ("all", "all approval years")):
            x = sec["classification"][k][basis]
            put(f"{name}, {bl}", x["loans"], x["status_defaulted"], x["date_defaulted"], x["default_discrepancy"],
                x["any_discrepancy"], x["status_cum_def"], x["date_cum_def"])
    la = sec.get("loan_age")
    if la:
        put("Average loan age basis (F1 / F2)", b=True)
        put(la["rule"])
        put("Active loans", "With a valid age", "of which 0 months (valid)", *[f"Excluded: {k}" for k in la["excluded"]], b=True)
        put(la["active_loans"], la["valid"], la["valid_zero_months"], *la["excluded"].values())
        gap()
    cmp_ = sec.get("comparison")
    put("Release comparison", b=True)
    if cmp_:
        put(f"Aggregate counts {cmp_['previous']} -> {cmp_['current']}. FOIA publishes no loan identifier: candidate "
            "matches use approval-time fields and are not confirmed identities. A loan no longer flagged is NOT "
            "reported as corrected or resolved. A loan can also leave categories A or C only because the later "
            "reporting date has passed its date.")
        put("Category", f"Loans {cmp_['previous']}", f"Loans {cmp_['current']}", "Change in aggregate count",
            "Earlier exceptions candidate-matched", "of which still flagged", "of which not flagged in the later release",
            "Earlier exceptions without a reliable match", b=True)
        for c in CODES:
            x = cmp_["categories"][c]
            put(f"{c}. {TITLES[c]}", x["prev_loans"], x["cur_loans"], x["change"], x["prev_candidate_matched"],
                x["prev_still_flagged"], x["prev_not_flagged_later"], x["prev_no_reliable_match"])
    else:
        put("No earlier release is available for comparison.")
    gap()
    put("This lender's loans with an exception (published values)", b=True)
    put("Loan reference", "Source file", "CSV line", "Categories", "Approved FY2000 onward", *EVIDENCE_FIELDS,
        "Effect in this analysis", b=True)
    for e in sec["evidence"]:
        put(e["ref"], e["file"], e["line"], ", ".join(e["categories"]), "Yes" if e["fy2000"] else "No",
            *[e["published"].get(k, "") for k in EVIDENCE_FIELDS], e["effect"])
    if not sec["evidence"]:
        put("None: this lender has no loan in any exception category.")
    put("Source files (SHA-256)", "; ".join(f"{f['name']} {f['sha256']}" for f in sec["files"]))
    for col, w in zip("ABCDEFGHIJKLMNOP", (34, 60, 14, 16, 16, 18, 40, 40, 14, 16, 16, 16, 16, 16, 16, 60)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A4"
    return SHEET


def undisbursed_in_window(rel, selection, horizon=None):
    """The lender's approvals in the horizon that were never disbursed (LoanStatus present, not CANCLD, no
    FirstDisbursementDate): outside the analysed population by the existing eligibility rule; disclosed (D7)."""
    mine = lender_loans({"loans": rel.get("undisbursed", [])}, selection)
    if horizon and horizon.get("filter"):
        mine = [x for x in mine if x["approval_date"] and horizon["start"] <= x["approval_date"] <= horizon["end"]]
    by = Counter(x["status"] for x in mine)
    rule = ("Approved in the window but never disbursed (no FirstDisbursementDate); outside the analysed "
            "population by the existing eligibility rule, so not in any figure. Cancelled loans are not counted.")
    if horizon and horizon.get("basis") == "disbursement":     # §9.12: kept as a separate approval-based disclosure
        rule = ("Separate approval-based disclosure: loans with an ApprovalDate in the window that were never disbursed "
                "(no FirstDisbursementDate). The analysis selects loans by FirstDisbursementDate, so these loans are "
                "outside every figure. Cancelled loans are not counted.")
    return {"loans": len(mine), "orig": sum(x["orig"] for x in mine), "by_status": dict(sorted(by.items())),
            "rule": rule}
