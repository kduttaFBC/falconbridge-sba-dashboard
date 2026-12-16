"""Section-specific Excel audit downloads.

Each download holds, for one section of one analysis: the population and filters applied, the supporting loan records
with every determination the application made (eligibility, exclusion reason, status group, horizon, FY2000+, size
group, vintage / Date exception, valid age, industry, charge-off year), formulas that recompute every displayed figure
from those records (numerator, denominator, value), the application's figure beside each, and a PASS / FAIL check.
Nothing is pasted as a bare value: every recomputed figure is a live Excel formula over the Loans sheet (or, for the
SBA benchmark, over the industry aggregates sheet - SBA loan-level rows, 1.4M records, are not exported).

Privacy: loans are identified by the drill-down's stable reference (lending_activity.loan_ref); borrower name, street,
city and ZIP are never written. Downloads are built on request for the signed-in owner, streamed (openpyxl write-only)
to a temporary file, and never stored by the application.
Methodology: no calculation is changed or re-implemented for display; the application values come from the payload
the dashboard shows (or the frozen payload of a Saved Analysis)."""
import tempfile
from datetime import date, datetime

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import eligibility as EL
from . import generator_bridge as GB
from . import lending_activity as LA
from . import traceability as TR

C, S, TA, B = GB.GC, GB.S, GB.TA, GB.B
import validation as V                     # noqa: E402  generator module (on sys.path via generator_bridge)
VERSION = "audit-1.0"
SECTIONS = {"eligibility": "Eligibility and population reconciliation",
            "headline": "Performance Summary: totals, size groups and subprograms",
            "vintages": "Vintages",
            "industries": "Industries",
            "status": "Loan status and charge-offs by year",
            "benchmark": "Bank vs SBA benchmark",
            "activity": "Lending activity",
            "prepayment": "Prepayments, liquidations and loss severity"}
DX = TA.DX
HDR_FONT, HDR_FILL = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3864")
BOLD = Font(bold=True)
USD, INT, PCT, NUM, DATE = "#,##0.00", "#,##0", "0.0000%", "0.00", "yyyy-mm-dd"
TOL = {"count": 0, "amount": 0.005, "ratio": 1e-9}
FMT = {"count": INT, "amount": USD, "ratio": PCT, "months": NUM}


# ---------------------------------------------------------------- loan sheet
def _num(r, f):
    v = (r.get(f) or "").strip()
    try:
        return float(v) if v else None
    except ValueError:
        return v


def _date(r, f):
    v = (r.get(f) or "").strip()
    if not v:
        return None
    try:
        return S.parse_date(v)
    except (ValueError, TypeError, IndexError):
        return v


def _yn(b):
    return "Y" if b else "N"


class Ctx:
    """Everything one download needs, resolved once."""

    def __init__(self, payload, ext, rows, as_of, status_map, horizon, threshold, include_excluded):
        self.p, self.ext, self.rows, self.as_of, self.sm = payload, ext, rows, as_of, status_map
        self.h, self.t = horizon, threshold
        b = payload["bank"]["full"]["total"]
        self.sectors = [r["name"] for r in b["industry"]]
        self.subprograms = [r["name"] for r in b["subprogram"]]
        self.ind_ix = {s: i + 1 for i, s in enumerate(self.sectors)}
        self.sub_ix = {s: i + 1 for i, s in enumerate(self.subprograms)}
        selected = {id(r) for r in rows}
        recs = [(r, True, id(r) in selected) for r in ext["rows"]]
        if include_excluded:
            recs += [(r, False, False) for r in ext.get("excluded_rows", [])]
        self.recs = recs
        self.n = len(recs)


# key, header, number format, value(ctx, row, eligible, in_population)
def _age(ctx, r, e):
    if not e:
        return None, None
    st, m = V.age_status(r, ctx.as_of)
    return st, m


LOAN_COLS = [
    ("ref", "Loan reference (stable; no loan number in SBA FOIA)", None, lambda c, r, e, i: r.get(EL.REF_FIELD) or LA.loan_ref(r)),
    ("bank", "BankName", None, lambda c, r, e, i: r.get("BankName", "")),
    ("state", "BankState", None, lambda c, r, e, i: r.get("BankState", "")),
    ("cert", "BankFDICNumber", None, lambda c, r, e, i: r.get("BankFDICNumber", "")),
    ("loc", "LocationID", None, lambda c, r, e, i: r.get("LocationID", "")),
    ("status", "LoanStatus (published)", None, lambda c, r, e, i: r.get(C.F_LOAN_STATUS, "").strip()),
    ("group", "Status group (FalconBridge Lookup!J:K)", None,
     lambda c, r, e, i: c.sm.get(r[C.F_LOAN_STATUS].strip(), "") if e else "(excluded)"),
    ("elig", "Eligible (Y/N)", None, lambda c, r, e, i: _yn(e)),
    ("reason", "Exclusion reason (application rule)", None, lambda c, r, e, i: "" if e else r[S.EXCLUSION_FIELD]),
    ("detail", "Reconciliation category", None, lambda c, r, e, i: "Eligible" if e else EL.detail_of(r)),
    ("inh", "In analysis population (eligible and in horizon) (Y/N)", None, lambda c, r, e, i: _yn(i)),
    ("fy", "Approved FY2000 onward (Y/N)", None, lambda c, r, e, i: _yn(GB.HZ.in_floor(r, c.h))),
    ("size", "Size group (GrossApproval rounded > threshold)", None,
     lambda c, r, e, i: "Above" if TA.is_above(r, c.t) else "At or below"),
    ("vint", "Vintage (year of FirstDisbursementDate; after AsOfDate = Date exceptions)", None,
     lambda c, r, e, i: TA.vintage_of(r, c.as_of) if e else None),
    ("agev", "Valid age (Y/N)", None, lambda c, r, e, i: _yn(_age(c, r, e)[0] == V.AGE_VALID)),
    ("age", "Age in months at AsOfDate (valid ages only)", NUM, lambda c, r, e, i: _age(c, r, e)[1]),
    ("ind", "Industry # (row of the lender's industry list)", INT,
     lambda c, r, e, i: c.ind_ix.get(r.get(C.F_SECTOR) or C.NA_SECTOR, 0) if e else None),
    ("sub", "Subprogram #", INT, lambda c, r, e, i: c.sub_ix.get(r.get(C.F_SUBPROGRAM), 0) if e else None),
    ("na", "NaicsDescription is N/A (Y/N)", None, lambda c, r, e, i: _yn((r.get(C.F_SECTOR) or C.NA_SECTOR) == C.NA_SECTOR)),
    ("fdyear", "YEAR(FirstDisbursementDate) (template FOIA!AO)", INT,
     lambda c, r, e, i: S.parse_date(r[C.F_FIRST_DISBURSEMENT]).year if e else None),
    ("trows", "In original template headline rows (1991-2026, not N/A) (Y/N)", None,
     lambda c, r, e, i: _yn(e and EL.in_template_rows(r))),
    ("coyear", "Charge-off year (status CHGOFF only; after AsOfDate = Date exceptions; blank = no date)", None,
     lambda c, r, e, i: TA.event_year(r, "ChargeOffDate", c.as_of) if e and c.sm.get(r[C.F_LOAN_STATUS].strip()) == "CHGOFF" else None),
    ("gross", "GrossApproval", USD, lambda c, r, e, i: _num(r, "GrossApproval") or 0.0),
    ("guar", "SBAGuaranteedApproval", USD, lambda c, r, e, i: _num(r, "SBAGuaranteedApproval") or 0.0),
    ("coamt", "GrossChargeOffAmount", USD, lambda c, r, e, i: _num(r, "GrossChargeOffAmount") or 0.0),
    ("appr", "ApprovalDate", DATE, lambda c, r, e, i: _date(r, "ApprovalDate")),
    ("apprfy", "ApprovalFiscalYear", None, lambda c, r, e, i: _num(r, "ApprovalFiscalYear")),
    ("fd", "FirstDisbursementDate", DATE, lambda c, r, e, i: _date(r, C.F_FIRST_DISBURSEMENT)),
    ("pifd", "PaidInFullDate", DATE, lambda c, r, e, i: _date(r, "PaidInFullDate")),
    ("cod", "ChargeOffDate", DATE, lambda c, r, e, i: _date(r, "ChargeOffDate")),
    ("term", "TermInMonths", None, lambda c, r, e, i: _num(r, "TermInMonths")),
    ("naics", "NaicsCode", None, lambda c, r, e, i: r.get("NaicsCode", "")),
    ("sector", "NaicsDescription", None, lambda c, r, e, i: r.get(C.F_SECTOR, "")),
    ("subprogram", "Subprogram", None, lambda c, r, e, i: r.get(C.F_SUBPROGRAM, "")),
    ("asof", "AsOfDate", DATE, lambda c, r, e, i: _date(r, C.F_AS_OF)),
]
COL = {k: get_column_letter(i + 1) for i, (k, *_rest) in enumerate(LOAN_COLS)}


def _event_year(c, r, e, field):
    """Prepayment engine convention (webapp/prepayment.py, validated F4 rule): the calendar year of the event when
    the loan was disbursed on or before the AsOfDate and the event is on or before it; 'Date exceptions' when either
    is after it; blank when there is no event date."""
    if not e:
        return None
    ev = _date(r, field)
    if ev is None:
        return None
    fd = S.parse_date(r[C.F_FIRST_DISBURSEMENT])
    return DX if fd > c.as_of or ev > c.as_of else ev.year


# columns written only in the sections that need them, after LOAN_COLS (the other sections' Loans sheets unchanged)
SECTION_COLS = {"prepayment": [
    ("pifyr", "Paid-in-full year (YEAR(PaidInFullDate), any status; after AsOfDate = Date exceptions)", None,
     lambda c, r, e, i: _event_year(c, r, e, "PaidInFullDate")),
    ("coyrall", "Charge-off year (YEAR(ChargeOffDate), any status; after AsOfDate = Date exceptions)", None,
     lambda c, r, e, i: _event_year(c, r, e, "ChargeOffDate"))]}
for _sec, _cols in SECTION_COLS.items():
    for _j, (_k, *_rest) in enumerate(_cols):
        COL[_k] = get_column_letter(len(LOAN_COLS) + _j + 1)
FORBIDDEN_FIELDS = ("BorrName", "BorrStreet", "BorrCity", "BorrZip")


def _cell(ws, v, fmt=None, font=None):
    c = WriteOnlyCell(ws, value=v)
    if fmt:
        c.number_format = fmt
    if font:
        c.font = font
    return c


def _header(ws, names, widths=None):
    for i, w in enumerate(widths or []):                 # write-only: dimensions before the first row
        ws.column_dimensions[get_column_letter(i + 1)].width = w
    ws.append([_cell(ws, n, font=HDR_FONT) for n in names])


def write_loans(wb, ctx):
    ws = wb.create_sheet("Loans")
    ws.freeze_panes = "B2"
    cols = LOAN_COLS + SECTION_COLS.get(getattr(ctx, "section", None), [])
    for i, (k, *_r) in enumerate(cols):
        ws.column_dimensions[get_column_letter(i + 1)].width = 14
    cons = GB.HZ.is_consolidated(ctx.h)          # §9.12: the FY2000-onward population is on FirstDisbursementDate
    ws.append([_cell(ws, "Disbursed FY2000 onward (from 1999-10-01) (Y/N)" if cons and k == "fy" else h, font=HDR_FONT)
               for k, h, _, _ in cols])
    for r, e, i in ctx.recs:
        row = []
        for k, _, fmt, fn in cols:
            v = fn(ctx, r, e, i)
            if isinstance(v, (date, datetime)) and not fmt:
                fmt = DATE
            row.append(_cell(ws, v, fmt) if fmt and v is not None else v)
        ws.append(row)


# ---------------------------------------------------------------- formulas
def rng(ctx, k):
    return f"Loans!${COL[k]}$2:${COL[k]}${ctx.n + 1}"


def _q(v):
    if isinstance(v, (int, float)):
        return repr(v) if isinstance(v, float) else str(v)
    return '"' + str(v).replace('"', '""') + '"'


def _crit(ctx, crit):
    return ",".join(f"{rng(ctx, k)},{_q(v)}" for k, v in crit)


def countifs(ctx, crit):
    return f"COUNTIFS({_crit(ctx, crit)})"


def sumifs(ctx, col, crit):
    return f"SUMIFS({rng(ctx, col)},{_crit(ctx, crit)})"


def _crit_text(crit):
    names = {k: h for k, h, _, _ in LOAN_COLS + [c for v in SECTION_COLS.values() for c in v]}
    return "; ".join(f"{names[k].split(' (')[0]} = {v}" for k, v in crit)


# component measures: key, label, kind, aggregate column (None = count), extra criteria, definition
BANK_COMPONENTS = [
    ("loans", "Loans originated (#)", "count", None, [], "COUNT of loans"),
    ("orig", "Original gross approval ($)", "amount", "gross", [], "SUM GrossApproval"),
    ("guar", "Original SBA-guaranteed approval ($)", "amount", "guar", [], "SUM SBAGuaranteedApproval"),
    ("active", "Active loans (#)", "count", None, [("group", "EXEMPT")], "COUNT, status group EXEMPT"),
    ("active_orig", "Original amount of active loans ($)", "amount", "gross", [("group", "EXEMPT")],
     "SUM GrossApproval, status group EXEMPT"),
    ("age_loans", "Active loans with a valid age (#)", "count", None, [("group", "EXEMPT"), ("agev", "Y")],
     "COUNT, status group EXEMPT, valid age"),
    ("age_sum", "Sum of valid ages (months)", "months", "age", [("group", "EXEMPT"), ("agev", "Y")],
     "SUM age in months, status group EXEMPT, valid age"),
    ("chgoff", "Charged-off loans (#)", "count", None, [("group", "CHGOFF")], "COUNT, status group CHGOFF"),
    ("chgoff_orig", "Original amount of charged-off loans ($)", "amount", "gross", [("group", "CHGOFF")],
     "SUM GrossApproval, status group CHGOFF"),
    ("chgoff_amt", "Gross charge-off amount ($)", "amount", "coamt", [("group", "CHGOFF")],
     "SUM GrossChargeOffAmount, status group CHGOFF"),
    ("pif_orig", "Original amount of paid-in-full loans ($)", "amount", "gross", [("group", "P I F")],
     "SUM GrossApproval, status group P I F"),
    ("purch_orig", "Original amount PURCH(NOT C/O) ($)", "amount", "gross", [("status", "PURCH(NOT C/O)")],
     "SUM GrossApproval, LoanStatus PURCH(NOT C/O)"),
]
# ratio / derived measures: key, label, kind, numerator key, denominator key, op, definition
BANK_RATIOS = [
    ("unguar", "Original unguaranteed approval ($)", "amount", "orig", "guar", "sub", "orig - guar"),
    ("avg", "Average original loan ($)", "amount", "orig", "loans", "div", "orig / loans"),
    ("age", "Average age of active loans with a valid age (months)", "ratio", "age_sum", "age_loans", "div",
     "sum of valid ages / active loans with a valid age"),
    ("cum_def", "% Cum. Defaulted", "ratio", "chgoff_orig", "orig", "div", "chgoff_orig / orig"),
    ("severity", "% Loss Severity", "ratio", "chgoff_amt", "chgoff_orig", "div", "chgoff_amt / chgoff_orig"),
    ("cum_loss", "% Cum. Loss", "ratio", "chgoff_amt", "orig", "div", "chgoff_amt / orig"),
    ("pif_pct", "% Paid in full", "ratio", "pif_orig", "orig", "div", "pif_orig / orig"),
    ("purch_pct", "PURCH(NOT C/O) (%)", "ratio", "purch_orig", "orig", "div", "purch_orig / orig"),
]
SHORT = ("loans", "orig", "active", "chgoff", "chgoff_orig", "chgoff_amt", "cum_def", "severity", "cum_loss")
CALC_HEAD = ["Check #", "Line", "History", "Size group", "Population filter", "Measure", "Definition",
             "Numerator (formula)", "Denominator (formula)", "Recomputed (formula)", "Application value",
             "Difference", "Tolerance", "Check", "Traceability"]


class Calc:
    def __init__(self, wb, ctx, title="Calc"):
        self.ws = wb.create_sheet(title)
        self.ctx = ctx
        self.r = 1
        self.n = 0
        self.ws.freeze_panes = "C2"
        _header(self.ws, CALC_HEAD, [8, 34, 12, 12, 46, 34, 40, 50, 30, 18, 18, 14, 10, 14, 14])

    def _app(self, app, key):
        if app is None or key not in app:
            return "not recorded"
        v = app[key]
        return "n/a" if v is None or v == "" else v

    def row(self, line, hist, group, ftext, key, label, definition, num, den, value, app, kind, trace, op=None):
        """num / den: formulas (without '='), or None. value: formula (without '=')."""
        self.r += 1
        self.n += 1
        r = self.r
        ws = self.ws
        fmt = FMT.get(kind, USD)
        a = "n/a" if app is None else app
        chk = (f'=IF(K{r}="(component)","component",IF(K{r}="not recorded","NOT RECORDED",IF(ISTEXT(K{r}),'
               f'IF(AND(ISTEXT(J{r}),J{r}=K{r}),"PASS","FAIL"),IF(ISTEXT(J{r}),"FAIL",'
               f'IF(ABS(J{r}-K{r})<=M{r},"PASS","FAIL")))))')
        ws.append([self.n, line, hist, group, ftext, label, definition,
                   _cell(ws, "=" + num, fmt if den is None else None) if num else None,
                   _cell(ws, "=" + den) if den else None,
                   _cell(ws, "=" + value, fmt),
                   _cell(ws, a, fmt) if not isinstance(a, str) else a,
                   f'=IF(OR(ISTEXT(J{r}),ISTEXT(K{r})),"",J{r}-K{r})',
                   TOL.get(kind, 0.005 if kind == "months" else 0), chk, trace])
        return r

    def bank_line(self, line, hist, group, crit, app, keys=None, trace="", extra_ratios=()):
        """Every PerformanceSummary K:W measure of one population (crit) beside the application's values."""
        ftext = _crit_text(crit)
        where = {}
        need = set(keys) if keys else None
        if need is not None:                                    # components the requested ratios need
            for k, _, _, n_, d_, _, _ in BANK_RATIOS:
                if k in need:
                    need |= {n_, d_}
        for k, label, kind, col, extra, definition in BANK_COMPONENTS:
            if need is not None and k not in need:
                continue
            c = crit + extra
            f = countifs(self.ctx, c) if col is None else sumifs(self.ctx, col, c)
            # a component the section does not display (only its ratios are shown) is a component, not a missing value
            shown = app is not None and k in app
            appv = self._app(app, k) if shown or (keys and k in keys and k != "age_sum") else "(component)"
            r = self.r + 1
            where[k] = self.row(line, hist, group, ftext, k, label, definition, f, None, f"H{r}", appv, kind,
                                TR.BY_KEY.get(k, {}).get("tracker", trace) or trace)
        for k, label, kind, n_, d_, op, definition in list(BANK_RATIOS) + list(extra_ratios):
            if keys and k not in keys:
                continue
            r = self.r + 1
            nref, dref = f"J{where[n_]}", (f"J{where[d_]}" if d_ in where else d_)
            val = f"H{r}-I{r}" if op == "sub" else f'IF(I{r}=0,"n/a",H{r}/I{r})'
            where[k] = self.row(line, hist, group, ftext, k, label, definition, nref, dref, val, self._app(app, k),
                                kind, TR.BY_KEY.get(k, {}).get("tracker", trace) or trace, op)
        return where


# ---------------------------------------------------------------- sheets common to every download
def write_readme(wb, ctx, section, meta, calc_sheets):
    ws = wb.create_sheet("README", 0)
    ws.column_dimensions["A"].width = 46
    ws.column_dimensions["B"].width = 110
    c, h = ctx.p["criteria"], ctx.h or {}
    rows = [("FalconBridge SBA 7(a) analysis - Excel audit download", None),
            ("Section", SECTIONS[section]),
            ("Lender", f"{c['bank_name']}, {c['bank_state']} (FDIC certificate {c.get('cert') or '-'}; "
                       f"LocationIDs {', '.join(c.get('location_ids') or []) or 'all'})"),
            ("SBA FOIA release", f"{c['period']} (AsOfDate {c['as_of']})"),
            *([("Source integrity", meta["integrity"])] if meta.get("integrity") else []),
            ("Analysis horizon", (f"{h.get('label', '')}: loans {GB.HZ.verb(h)} {h.get('start')} to {h.get('end')}"
                                  if h.get("filter") else "Full history (every "
                                  f"{'disbursement' if GB.HZ.is_consolidated(h) else 'approval'} year)")),
            ("Size threshold", f"${ctx.t:,} (Standard: GrossApproval rounded to whole dollars > threshold)"),
            *([("Analysis criteria", h.get("description", "") + f"; loan segment {GB.HZ.SEGMENT_LABELS[h['segment']]}; "
                f"N/A and missing NAICS {'included' if h['include_na'] else 'excluded'} (consolidated criteria, client "
                "approval 14 December 2026)")] if GB.HZ.is_consolidated(h) else []),
            ("Source of application values", meta["source"]),
            ("Generated", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            ("Versions", "; ".join(f"{k} {v}" for k, v in (ctx.p.get("versions") or {}).items()) +
             f"; audit {VERSION}; eligibility {EL.VERSION}; traceability {TR.VERSION}"),
            (None, None),
            ("Reconciliation result", None)]
    for name in calc_sheets:
        rows += [(f"{name}: checks", f"=COUNTA('{name}'!N:N)-1"),
                 (f"{name}: PASS", f"=COUNTIF('{name}'!N:N,\"PASS\")"),
                 (f"{name}: FAIL", f"=COUNTIF('{name}'!N:N,\"FAIL\")"),
                 (f"{name}: not recorded in a saved analysis", f"=COUNTIF('{name}'!N:N,\"NOT RECORDED\")")]
    fails = "+".join(f"COUNTIF('{n}'!N:N,\"FAIL\")" for n in calc_sheets) or "0"
    rows += [("Every application figure reproduced from the supporting data", f'=IF({fails}=0,"YES","NO - see FAIL rows")'),
             (None, None),
             ("How to read this workbook", None),
             ("Loans", "One row per loan record in the section's population (eligibility: every record of the lender, "
                       "excluded ones included), with every determination the application made. Filter it freely."),
             ("Calc", "One row per displayed figure: its definition, the numerator and denominator as live formulas over "
                      "Loans, the recomputed value, the application value, the difference and PASS / FAIL. Ratios "
                      "reference the numerator and denominator rows of the same line."),
             ("Filters", "Every criterion used, with its Loans column."),
             ("Methods", "Traceability: FalconBridge workbook requirement, formula, numerator, denominator, population, "
                         "default definition, coverage and basis of each figure."),
             ("Privacy", "No borrower name, street, city or ZIP code is included. Loans are identified by the "
                         "application's stable reference. Confidential: FalconBridge internal use only."),
             ("Amounts", "Original approval amounts and gross charge-offs from the public SBA FOIA file; not current "
                         "balances.")]
    rows += [(k, v) for k, v in meta.get("notes", [])]
    for k, v in rows:
        ws.append([_cell(ws, k, font=BOLD) if k else None, v])


def write_filters(wb, ctx, extra=()):
    ws = wb.create_sheet("Filters")
    _header(ws, ["Criterion", "Rule", "Loans column"], [44, 100, 16])
    sm = ", ".join(f"{k} -> {v}" for k, v in sorted(ctx.sm.items()))
    rows = [("Lender identity", "BankName and BankState as published, restricted to the resolved FDIC certificate and "
                                "LocationIDs", "bank / state / cert / loc"),
            ("Eligible", "Excluded when LoanStatus is blank, LoanStatus = CANCLD, FirstDisbursementDate is blank, or "
                         "PaidInFullDate / ChargeOffDate is earlier than FirstDisbursementDate (source_data."
                         "exclusion_reason; the last rule: client decision 15 December 2026, also applied to the SBA "
                         "benchmark)", COL["elig"]),
            ("Reconciliation category", "Records without FirstDisbursementDate split into: LoanStatus COMMIT; "
                                        "ChargeOffDate present; PaidInFullDate present; other", COL["detail"]),
            ("Status group", "FalconBridge Lookup!J:K: " + sm, COL["group"]),
            ("Analysis population", ("Eligible and meeting the analysis criteria: FirstDisbursementDate inside the "
                                     "analysis horizon, the loan segment and the N/A option (consolidated criteria)"
                                     if GB.HZ.is_consolidated(ctx.h) else "Eligible and ApprovalDate inside the analysis "
                                     "horizon (Full history: every eligible loan)"), COL["inh"]),
            ("FY2000 onward", "FirstDisbursementDate on or after 1999-10-01" if GB.HZ.is_consolidated(ctx.h)
             else "ApprovalFiscalYear >= 2000", COL["fy"]),
            ("Size group", f"Above: GrossApproval rounded to whole dollars > ${ctx.t:,}; otherwise At or below", COL["size"]),
            ("Vintage", f"YEAR(FirstDisbursementDate); disbursed after the AsOfDate ({ctx.as_of}) -> 'Date exceptions'",
             COL["vint"]),
            ("Valid age", "Active loan disbursed on or before the AsOfDate; months = DATEDIF(FirstDisbursementDate, "
                          "AsOfDate, 'm')", COL["agev"]),
            ("Industry #", "Position of NaicsDescription in the lender's industry list (Calc 'Line' names it); N/A last",
             COL["ind"]),
            ("Charge-off year", "Status group CHGOFF only: YEAR(ChargeOffDate); after the AsOfDate (or disbursed after "
                                "it) -> 'Date exceptions'; blank when no ChargeOffDate", COL["coyear"]),
            ("Original template rows", "YEAR(FirstDisbursementDate) 1991-2026 and NaicsDescription not 'N/A' "
                                       "(FalconBridge template headline, information)", COL["trows"])]
    for r in list(rows) + list(extra):
        ws.append(list(r))


def write_methods(wb, section, extra_rows=(), consolidated=False):
    ws = wb.create_sheet("Methods")
    heads = ["Key", "Figure", "FalconBridge workbook requirement", "Formula", "Numerator", "Denominator", "Population",
             "Default definition", "Coverage", "Basis", "Requirement ID"]
    _header(ws, heads, [14, 30, 36, 50, 30, 30, 44, 30, 16, 60, 12])
    for e in TR.for_section(section, consolidated):
        ws.append([e[k] for k in TR.FIELDS])
    for r in extra_rows:
        ws.append(list(r))


# ---------------------------------------------------------------- sections
HIST = (("full", "Full history"), ("fy2000", "FY2000+"))
GRP = (("total", "Total"), ("above", "Above"), ("below", "At or below"))


def _base(h, g):
    crit = [("inh", "Y")]
    if h == "fy2000":
        crit.append(("fy", "Y"))
    if g == "above":
        crit.append(("size", "Above"))
    elif g == "below":
        crit.append(("size", "At or below"))
    return crit


def _population_lines(calc, ctx):
    ident = ctx.p.get("identity", {})
    calc.row("Population", "", "", "Eligible (Y)", "eligible", "Eligible loans of the lender", "COUNT, Eligible = Y",
             countifs(ctx, [("elig", "Y")]), None, f"H{calc.r + 1}", ident.get("eligible", "not recorded"), "count", "E-01")
    calc.row("Population", "", "", "In analysis population (Y)", "analysis", "Loans in the analysis population",
             "COUNT, in analysis population = Y", countifs(ctx, [("inh", "Y")]), None, f"H{calc.r + 1}",
             ident.get("in_horizon", "not recorded"), "count", "-")


def sec_eligibility(wb, ctx):
    e = ctx.p.get("eligibility") or {}
    calc = Calc(wb, ctx)
    ident = ctx.p.get("identity", {})
    src_r = calc.row("Source", "", "", "All lender records", "source", "Lender records in the SBA FOIA release",
                     "ROWS of Loans", f"ROWS({rng(ctx, 'ref')})", None, f"H{calc.r + 1}",
                     ident.get("records", "not recorded"), "count", "E-01")
    calc.row("Source", "", "", "All lender records", "source_orig", "Original gross approval, all records ($)",
             "SUM GrossApproval", f"SUM({rng(ctx, 'gross')})", None, f"H{calc.r + 1}",
             (e.get("source") or {}).get("orig", "not recorded"), "amount", "E-01")
    reason_rows = []
    excl_counts = ident.get("excluded_counts") or {}
    for x in e.get("exclusions", []):
        rr = calc.row("Exclusion", "", "", f"Exclusion reason = {x['reason']}", "excluded", f"Excluded: {x['label']}",
                      "COUNT by exclusion reason", countifs(ctx, [("reason", x["reason"])]), None, f"H{calc.r + 1}",
                      excl_counts.get(x["reason"], 0), "count", "E-02/E-03")
        reason_rows.append(rr)
        calc.row("Exclusion", "", "", f"Exclusion reason = {x['reason']}", "excluded_orig",
                 f"Excluded: {x['label']} - original amount ($)", "SUM GrossApproval by exclusion reason",
                 sumifs(ctx, "gross", [("reason", x["reason"])]), None, f"H{calc.r + 1}", x["orig"], "amount", "E-02/E-03")
        for d in x["detail"]:
            calc.row("Exclusion detail", "", "", f"Reconciliation category = {d['category']}", "detail",
                     d["category"], "COUNT by reconciliation category", countifs(ctx, [("detail", d["category"])]),
                     None, f"H{calc.r + 1}", d["loans"], "count", "E-03")
            if d["chargeoff"]:
                calc.row("Exclusion detail", "", "", f"Reconciliation category = {d['category']}", "detail_co",
                         d["category"] + " - gross charge-off amount ($)", "SUM GrossChargeOffAmount by category",
                         sumifs(ctx, "coamt", [("detail", d["category"])]), None, f"H{calc.r + 1}", d["chargeoff"],
                         "amount", "E-03")
    el_r = calc.row("Eligible", "", "", "Eligible = Y", "eligible", "Eligible loans", "COUNT, Eligible = Y",
                    countifs(ctx, [("elig", "Y")]), None, f"H{calc.r + 1}", ident.get("eligible", "not recorded"),
                    "count", "E-01")
    minus = "-".join(f"J{r}" for r in reason_rows)
    calc.row("Eligible", "", "", "Source minus exclusions", "eligible_check", "Source records minus exclusions",
             "Lender records - every exclusion (must equal eligible loans)", f"J{src_r}" + (f"-({minus.replace('-', '+')})" if minus else ""),
             None, f"H{calc.r + 1}", ident.get("eligible", "not recorded"), "count", "E-01")
    calc.row("Eligible", "", "", "Eligible = Y", "eligible_orig", "Eligible loans - original amount ($)",
             "SUM GrossApproval, Eligible = Y", sumifs(ctx, "gross", [("elig", "Y")]), None, f"H{calc.r + 1}",
             (e.get("eligible") or {}).get("orig", "not recorded"), "amount", "E-01")
    calc.row("Analysis population", "", "", "In analysis population = Y", "analysis", "Analysis population (horizon)",
             "COUNT, in analysis population = Y", countifs(ctx, [("inh", "Y")]), None, f"H{calc.r + 1}",
             ident.get("in_horizon", "not recorded"), "count", "-")
    calc.row("Analysis population", "", "", "Eligible = Y; in analysis population = N", "outside",
             "Eligible loans outside the analysis horizon", "COUNT, Eligible = Y, in analysis population = N",
             countifs(ctx, [("elig", "Y"), ("inh", "N")]), None, f"H{calc.r + 1}",
             (e.get("outside_horizon") or {}).get("loans", "not recorded"), "count", "-")
    calc.row("FY2000+ comparison", "FY2000+", "", "In analysis population; FY2000+ = Y", "fy2000",
             "FY2000-onward comparison population", "COUNT, in analysis population, FirstDisbursementDate >= "
             "1999-10-01" if GB.HZ.is_consolidated(ctx.h) else "COUNT, in analysis population, ApprovalFiscalYear >= 2000",
             countifs(ctx, [("inh", "Y"), ("fy", "Y")]), None, f"H{calc.r + 1}",
             (e.get("fy2000") or {}).get("loans", "not recorded"), "count", "B-04")
    calc.row("Information", "", "", "In analysis population; N/A = Y", "na", "NaicsDescription 'N/A' loans",
             "COUNT, in analysis population, NaicsDescription N/A", countifs(ctx, [("inh", "Y"), ("na", "Y")]), None,
             f"H{calc.r + 1}", (e.get("na") or {}).get("loans", "not recorded"), "count", "E-06")
    calc.row("Information", "", "", "In analysis population; vintage = Date exceptions", "dx",
             "Disbursed after the AsOfDate (Date exceptions)", "COUNT, vintage = Date exceptions",
             countifs(ctx, [("inh", "Y"), ("vint", DX)]), None, f"H{calc.r + 1}",
             (e.get("date_exceptions") or {}).get("loans", "not recorded"), "count", "E-05")
    tm = e.get("template_method")
    if tm:
        k_r = calc.row("Original template method", "Full history", "", "In analysis population; template rows = Y",
                       "template_k6", "Template headline loans (K6)", "COUNT, YEAR(FD) 1991-2026, NaicsDescription not N/A",
                       countifs(ctx, [("inh", "Y"), ("trows", "Y")]), None, f"H{calc.r + 1}", tm["loans"], "count", "E-06")
        m_r = calc.row("Original template method", "Full history", "", "In analysis population; template rows = Y",
                       "template_m6", "Template headline original amount (M6)", "SUM GrossApproval, template rows",
                       sumifs(ctx, "gross", [("inh", "Y"), ("trows", "Y")]), None, f"H{calc.r + 1}", tm["orig"],
                       "amount", "E-06")
        n_r = calc.row("Original template method", "Full history", "", "In analysis population; status group CHGOFF (ALL rows)",
                       "template_s6_num", "Template S6 numerator: charged-off original amount, every row (N/A included)",
                       "SUM GrossApproval, status group CHGOFF, all rows", sumifs(ctx, "gross", [("inh", "Y"), ("group", "CHGOFF")]),
                       None, f"H{calc.r + 1}", "(component)", "amount", "E-06")
        r = calc.r + 1
        calc.row("Original template method", "Full history", "", "Numerator: all rows; denominator: template rows",
                 "template_s6", "Template % Cum. Defaulted (S6, mixed populations)", "S6 numerator / M6",
                 f"J{n_r}", f"J{m_r}", f'IF(I{r}=0,"n/a",H{r}/I{r})', tm["cum_def"], "ratio", "E-06")
        u_r = calc.row("Original template method", "Full history", "", "In analysis population; status group CHGOFF (ALL rows)",
                       "template_u6_num", "Template U6 numerator: gross charge-offs, every row (N/A included)",
                       "SUM GrossChargeOffAmount, status group CHGOFF, all rows",
                       sumifs(ctx, "coamt", [("inh", "Y"), ("group", "CHGOFF")]), None, f"H{calc.r + 1}", "(component)",
                       "amount", "E-06")
        r = calc.r + 1
        calc.row("Original template method", "Full history", "", "Numerator: all rows; denominator: template rows",
                 "template_u6", "Template % Cum. Loss (U6, mixed populations)", "U6 numerator / M6", f"J{u_r}", f"J{m_r}",
                 f'IF(I{r}=0,"n/a",H{r}/I{r})', tm["cum_loss"], "ratio", "E-06")
        app_total = ctx.p["bank"]["full"]["total"]["total"]
        calc.bank_line("Application method (headline row 6)", "Full history", "Total", [("inh", "Y")], app_total,
                       keys=("loans", "orig", "chgoff", "cum_def", "severity", "cum_loss"))
    b = e.get("benchmark") or {}
    sba = write_sba_population(wb, ctx)
    if sba:
        n1, n_last = sba
        calc.row("SBA benchmark population", "FY2000+", "", "All SBA industries", "bench_population",
                 "SBA benchmark population (all industries)", "SUM loan count over SBA_Industries (group All)",
                 f'SUMIFS(SBA_Industries!$D${n1}:$D${n_last},SBA_Industries!$A${n1}:$A${n_last},"All")', None,
                 f"H{calc.r + 1}", b.get("population_loans", "not recorded"), "count", "B-01")
        calc.row("SBA benchmark population", "FY2000+", "", "Lender's industries", "bench_matched",
                 "Industry-matched SBA benchmark loans", "SUM loan count, lender industry = Y, group All",
                 f'SUMIFS(SBA_Industries!$D${n1}:$D${n_last},SBA_Industries!$A${n1}:$A${n_last},"All",'
                 f'SBA_Industries!$C${n1}:$C${n_last},"Y")', None, f"H{calc.r + 1}",
                 b.get("industry_matched_loans", "not recorded"), "count", "B-01")
    ws = wb.create_sheet("Status_Map")
    _header(ws, ["LoanStatus", "Records", "Eligible", "Status group", "Rule source", "Records (formula)",
                 "Eligible (formula)", "Check"], [18, 10, 10, 14, 90, 16, 16, 10])
    for i, s in enumerate(e.get("status_map", []), start=2):
        st = "" if s["status"] == "(blank)" else s["status"]
        ws.append([s["status"], s["records"], s["eligible"], s["group"], s["source"],
                   f"=COUNTIFS({rng(ctx, 'status')},{_q(st) if st else '\"=\"'})",
                   f"=COUNTIFS({rng(ctx, 'status')},{_q(st) if st else '\"=\"'},{rng(ctx, 'elig')},\"Y\")",
                   f'=IF(AND(F{i}=B{i},G{i}=C{i}),"PASS","FAIL")'])
    return ["Calc"]


def write_sba_population(wb, ctx):
    """SBA_Industries: the SBA benchmark aggregated by industry and group (Combined_Sector columns), from the
    application's benchmark grouping; formulas for each industry's template measures."""
    tabs = ctx.tabs
    if tabs is None:
        return None
    ws = wb.create_sheet("SBA_Industries")
    heads = ["Group", "NaicsDescription", "Lender industry (Y/N)", "H Loan count", "I Est. outstanding count",
             "K Charged-off count (ChargeOffDate)", "N Original $", "O Est. outstanding original $",
             "Q Charged-off original $", "T Gross charge-off $", "W", "Z PURCH(NOT C/O) original $", "AA LIQUID original $",
             "% Cum. Defaulted = Q/N", "% Cum. Loss = T/N", "% Loss Severity = IF(T=0,\"\",cum loss / cum def)",
             "cum def x N", "severity x K", "PURCH % = Z/N", "PURCH % x N"]
    _header(ws, heads, [10, 50, 10] + [14] * 17)
    lender = {s.casefold() for s in ctx.sectors}
    r = 1
    first = 2
    for sfx, key, name in TA.BENCH_VIEW_GROUPS:
        label = "All" if key == "total" else name
        for s, m in tabs[sfx]["sector"].items():
            r += 1
            ws.append([label, s, _yn(s.casefold() in lender)] + list(m) + [
                f'=IF(G{r}=0,"n/a",I{r}/G{r})', f'=IF(G{r}=0,"n/a",J{r}/G{r})',
                f'=IF(G{r}=0,"n/a",IF(O{r}=0,"",O{r}/N{r}))', f'=IF(ISNUMBER(N{r}),N{r}*G{r},0)',
                f'=IF(ISNUMBER(P{r}),P{r}*F{r},0)', f'=IF(G{r}=0,"n/a",L{r}/G{r})', f'=IF(ISNUMBER(S{r}),S{r}*G{r},0)'])
    return first, r


def sec_headline(wb, ctx):
    calc = Calc(wb, ctx)
    _population_lines(calc, ctx)
    for h, hl in HIST:
        for g, gl in GRP:
            calc.bank_line("TOTAL", hl, gl, _base(h, g), ctx.p["bank"][h][g]["total"])
    for h, hl in HIST:
        for g, gl in GRP:
            for row in ctx.p["bank"][h][g]["subprogram"]:
                calc.bank_line(f"Subprogram: {row['name']}", hl, gl, _base(h, g) + [("sub", ctx.sub_ix[row["name"]])],
                               row, keys=SHORT)
    return ["Calc"]


def sec_vintages(wb, ctx):
    calc = Calc(wb, ctx)
    _population_lines(calc, ctx)
    for h, hl in HIST:
        for g, gl in GRP:
            blk = ctx.p["bank"][h][g]
            for row in blk["vintage"]:
                if not row.get("loans"):
                    calc.row(f"Vintage {row['year']}", hl, gl, "", "loans", "Loans originated (#)", "COUNT",
                             countifs(ctx, _base(h, g) + [("vint", row["year"])]), None, f"H{calc.r + 1}",
                             row.get("loans", 0), "count", "P-02")
                    continue
                calc.bank_line(f"Vintage {row['year']}", hl, gl, _base(h, g) + [("vint", row["year"])], row,
                               keys=SHORT + ("age", "purch_pct"))
            calc.bank_line("Date exceptions (disbursed after the AsOfDate)", hl, gl, _base(h, g) + [("vint", DX)],
                           blk.get("date_exceptions"), keys=SHORT)          # absent in analyses saved before F4
    return ["Calc"]


def sec_industries(wb, ctx):
    calc = Calc(wb, ctx)
    _population_lines(calc, ctx)
    for h, hl in HIST:
        for g, gl in GRP:
            blk = ctx.p["bank"][h][g]
            tot = calc.bank_line("TOTAL", hl, gl, _base(h, g), blk["total"], keys=("loans", "orig"))
            for row in blk["industry"]:
                crit = _base(h, g) + [("ind", ctx.ind_ix[row["name"]])]
                if not row.get("loans"):
                    calc.row(f"Industry: {row['name']}", hl, gl, _crit_text(crit), "loans", "Loans originated (#)",
                             "COUNT", countifs(ctx, crit), None, f"H{calc.r + 1}", row.get("loans", 0), "count", "E-07")
                    continue
                share = ("share", "% of total original amount", "ratio", "orig", f"J{tot['orig']}", "div",
                         "industry orig / total orig of the same history and size group")
                calc.bank_line(f"Industry: {row['name']}", hl, gl, crit, row, keys=SHORT + ("share",),
                               extra_ratios=(share,))
    return ["Calc"]


def sec_status(wb, ctx):
    calc = Calc(wb, ctx)
    _population_lines(calc, ctx)
    for g, gl in GRP:
        base = _base("full", g)
        for s in ctx.p.get("status", {}).get(g, []):
            crit = base + [("status", s["status"])]
            calc.row(f"LoanStatus {s['status']}", "Full history", gl, _crit_text(crit), "status_loans", "Loans (#)",
                     "COUNT by published LoanStatus", countifs(ctx, crit), None, f"H{calc.r + 1}", s["loans"], "count", "P-05")
            calc.row(f"LoanStatus {s['status']}", "Full history", gl, _crit_text(crit), "status_orig",
                     "Original amount ($)", "SUM GrossApproval by published LoanStatus", sumifs(ctx, "gross", crit), None,
                     f"H{calc.r + 1}", s["orig"], "amount", "P-05")
        d = ctx.p.get("chgoff_by_year", {}).get(g)
        if not d:
            continue
        cases = [(str(y["year"]), y["year"], y["loans"], y["amount"]) for y in d["years"]]
        dx = d.get("date_exceptions") or {}                            # absent in analyses saved before F4
        cases.append(("Date exceptions", DX, dx.get("loans", "not recorded"), dx.get("amount", "not recorded")))
        for label, val, n, amt in cases:
            crit = base + [("group", "CHGOFF"), ("coyear", val)]
            calc.row(f"Charge-offs {label}", "Full history", gl, _crit_text(crit), "co_loans", "Charged-off loans (#)",
                     "COUNT, status group CHGOFF, charge-off year", countifs(ctx, crit), None, f"H{calc.r + 1}", n,
                     "count", "H-03")
            calc.row(f"Charge-offs {label}", "Full history", gl, _crit_text(crit), "co_amount",
                     "Gross charge-off amount ($)", "SUM GrossChargeOffAmount, status group CHGOFF, charge-off year",
                     sumifs(ctx, "coamt", crit), None, f"H{calc.r + 1}", amt, "amount", "H-03")
        crit = base + [("group", "CHGOFF"), ("coyear", "=")]
        calc.row("Charge-offs without ChargeOffDate", "Full history", gl, "status group CHGOFF; charge-off year blank",
                 "co_undated", "Charged-off loans without a date (#)", "COUNT, status group CHGOFF, no ChargeOffDate",
                 countifs(ctx, crit), None, f"H{calc.r + 1}", d.get("undated", "not recorded"), "count", "H-03")
    return ["Calc"]


def sec_benchmark(wb, ctx):
    calc = Calc(wb, ctx)
    _population_lines(calc, ctx)
    sba = write_sba_population(wb, ctx)
    cmp_ = ctx.p.get("comparison", {})
    keys = ("loans", "orig", "avg", "chgoff", "chgoff_orig", "chgoff_amt", "cum_def", "severity", "cum_loss",
            "purch_orig", "purch_pct")
    for g, gl in GRP:
        # the comparison's bank figures are the FY2000+ block's (analysis.compute); every measure is checked against it
        app = dict(ctx.p["bank"]["fy2000"][g]["total"], **{k: v["bank"] for k, v in cmp_.get(g, {}).items()})
        bank = calc.bank_line("Bank, FY2000+", "FY2000+", gl, _base("fy2000", g), app, keys=keys)
        if not sba:
            continue
        sref = _sba_total(calc, ctx, sba, g, gl, {k: v["sba"] for k, v in cmp_.get(g, {}).items()})
        for k in ("cum_def", "severity", "cum_loss"):
            r = calc.r + 1
            calc.row("Difference (bank - SBA)", "FY2000+", gl, "", k + "_diff", f"Difference: {k}",
                     "bank FY2000+ - SBA (status-based vs date-based default)", f"J{bank[k]}", f"J{sref[k]}",
                     f'IF(OR(ISTEXT(H{r}),ISTEXT(I{r})),"n/a",H{r}-I{r})', calc._app(cmp_.get(g, {}).get(k), "diff"),
                     "ratio", "B-04")
    if sba:
        for g, gl in (("noncre", "Non-CRE (term proxy)"), ("cre", "CRE (term proxy)")):
            _sba_total(calc, ctx, sba, g, gl, ctx.p["benchmark"].get(g, {}).get("total"))
        for g, gl in GRP:
            name = {"total": "All", "above": "Standard", "below": "Small"}[g]
            for row in ctx.p.get("industry_comparison", {}).get(g, []):
                crit = _base("fy2000", g) + [("ind", ctx.ind_ix[row["name"]])]
                w = calc.bank_line(f"Industry: {row['name']}", "FY2000+", gl, crit,
                                   {"loans": row["loans"], "orig": row["orig"], "cum_def": row["bank_cum_def"],
                                    "cum_loss": row["bank_cum_loss"]}, keys=("loans", "orig", "cum_def", "cum_loss"))
                n1, nl = sba
                look = (lambda col: f'SUMIFS(SBA_Industries!${col}${n1}:${col}${nl},SBA_Industries!$A${n1}:$A${nl},'
                                    f'"{name}",SBA_Industries!$B${n1}:$B${nl},{_q(row["name"])})')
                for k, num, kind in (("sba_cum_def", "I", "ratio"), ("sba_cum_loss", "J", "ratio")):
                    r = calc.r + 1
                    calc.row(f"Industry: {row['name']}", "SBA FY2000+", name, "SBA_Industries row", k, k,
                             f"{'Q' if num == 'I' else 'T'} / N of the SBA industry row", look(num), look("G"),
                             f'IF(I{r}=0,"n/a",H{r}/I{r})', row[k], kind, "B-01")
    return ["Calc"]


def _sba_total(calc, ctx, sba, g, gl, app):
    """SBA benchmark total of one group as the template computes it (row 6): sums over the lender's industries,
    cum_def = SUMPRODUCT(cum def, N)/SUM(N), severity = SUMPRODUCT(severity, K)/SUM(K), cum loss = cum def x severity."""
    n1, nl = sba
    name = {"total": "All", "above": "Standard", "below": "Small", "noncre": "Non-CRE", "cre": "CRE"}[g]
    s = lambda col: (f'SUMIFS(SBA_Industries!${col}${n1}:${col}${nl},SBA_Industries!$A${n1}:$A${nl},"{name}",'   # noqa
                     f'SBA_Industries!$C${n1}:$C${nl},"Y")')
    app = app or {}
    out = {}
    line, hist = "SBA benchmark (lender's industries)", "SBA FY2000+"
    for k, label, col, kind in (("loans", "Loans (#)", "D", "count"), ("orig", "Original $", "G", "amount"),
                                ("chgoff", "Charged-off loans (#)", "F", "count")):
        out[k] = calc.row(line, hist, name, "SBA_Industries, lender industries", "sba_" + k, label, f"SUM {label}",
                          s(col), None, f"H{calc.r + 1}", calc._app(app, k), kind, "B-01")
    cdn = calc.row(line, hist, name, "", "sba_cdN", "SUMPRODUCT(industry cum def, N)", "template AE6 numerator",
                   s("Q"), None, f"H{calc.r + 1}", "(component)", "amount", "B-01")
    r = calc.r + 1
    out["cum_def"] = calc.row(line, hist, name, "", "sba_cum_def", "SBA % Cum. Defaulted",
                              "SUMPRODUCT(cum def, N) / SUM(N) (template AE6)", f"J{cdn}", f"J{out['orig']}",
                              f'IF(I{r}=0,"n/a",H{r}/I{r})', calc._app(app, "cum_def"), "ratio", "B-01")
    skn = calc.row(line, hist, name, "", "sba_sevK", "SUMPRODUCT(industry severity, K)", "template AF6 numerator",
                   s("R"), None, f"H{calc.r + 1}", "(component)", "amount", "B-05")
    r = calc.r + 1
    out["severity"] = calc.row(line, hist, name, "", "sba_severity", "SBA % Loss Severity",
                               "SUMPRODUCT(severity, defaulted count) / SUM(defaulted count) (template AF6)", f"J{skn}",
                               f"J{out['chgoff']}", f'IF(I{r}=0,"n/a",H{r}/I{r})', calc._app(app, "severity"), "ratio",
                               "B-05")
    r = calc.r + 1
    out["cum_loss"] = calc.row(line, hist, name, "", "sba_cum_loss", "SBA % Cum. Loss",
                               "% Cum. Defaulted x % Loss Severity (template AG6)", f"J{out['cum_def']}",
                               f"J{out['severity']}", f'IF(OR(ISTEXT(H{r}),ISTEXT(I{r})),"n/a",H{r}*I{r})',
                               calc._app(app, "cum_loss"), "ratio", "B-05")
    return out


def sec_activity(wb, ctx):
    calc = Calc(wb, ctx)
    _population_lines(calc, ctx)
    a = ctx.p.get("activity") or {}
    if a.get("empty"):
        return ["Calc"]
    comps = (("loans", "Loans (#)", "count", None, []), ("gross", "Gross approval ($)", "amount", "gross", []),
             ("guar", "SBA-guaranteed ($)", "amount", "guar", []),
             ("default_loans", "Loans in default status (#)", "count", None, [("group", "CHGOFF")]),
             ("default_gross", "Original amount in default status ($)", "amount", "gross", [("group", "CHGOFF")]),
             ("gross_chargeoff", "Gross charge-off amount ($)", "amount", "coamt", [("group", "CHGOFF")]))

    def line(label, crit, app):
        w = {}
        for k, lab, kind, col, extra in comps:
            c = crit + extra
            f = countifs(ctx, c) if col is None else sumifs(ctx, col, c)
            w[k] = calc.row(label, "Analysis population", "", _crit_text(crit), k, lab, lab, f, None,
                            f"H{calc.r + 1}", calc._app(app, k), kind, "D-01")
        r = calc.r + 1
        calc.row(label, "Analysis population", "", _crit_text(crit), "unguar", "Original unguaranteed ($)",
                 "gross - guaranteed", f"J{w['gross']}", f"J{w['guar']}", f"H{r}-I{r}", calc._app(app, "unguar"),
                 "amount", "D-01")
    for m in a.get("annual", []):
        line(f"Originations {m['period']}", [("inh", "Y"), ("vint", int(m["period"]))], m)
    dx = (a.get("date_exceptions") or {}).get("originations")
    if dx:
        line("Originations: Date exceptions", [("inh", "Y"), ("vint", DX)], dx)
    u = a.get("under_350k")
    if u:
        line("Loans under $350,000", [("inh", "Y"), ("gross", f"<{LA.KPI_UNDER}")], u)
    for e in (a.get("chargeoff_events") or {}).get("annual", []):
        crit = [("inh", "Y"), ("group", "CHGOFF"), ("coyear", int(e["period"]))]
        for k, lab, kind, col in (("loans", "Charge-off events (#)", "count", None),
                                  ("gross_chargeoff", "Gross charge-off amount ($)", "amount", "coamt")):
            f = countifs(ctx, crit) if col is None else sumifs(ctx, col, crit)
            calc.row(f"Charge-off events {e['period']}", "Analysis population", "", _crit_text(crit), k, lab, lab, f,
                     None, f"H{calc.r + 1}", calc._app(e, k), kind, "D-01")
    for row in (a.get("industry_year") or {}).get("industries", []):
        crit = [("inh", "Y"), ("ind", ctx.ind_ix.get(row["name"], 0)), ("vint", "<>" + DX)]
        for k, lab, kind, col in (("loans", "Loans (#)", "count", None), ("gross", "Gross approval ($)", "amount", "gross")):
            f = countifs(ctx, crit) if col is None else sumifs(ctx, col, crit)
            calc.row(f"Industry: {row['name']}", "Analysis population", "", _crit_text(crit), k, lab,
                     lab + " (Date exceptions excluded)", f, None, f"H{calc.r + 1}", calc._app(row, k), kind, "D-01")
    return ["Calc"]


def sec_prepayment(wb, ctx):
    """Prepayment engine (webapp/prepayment.py), client-confirmed methodology. Bank: every figure recomputed from the
    Loans sheet; the opening balance is recomputed in closed form (originations - payoffs - charge-offs dated before
    the year), an independent check of the application's roll-forward. SBA benchmark: the release's industry x year
    aggregates for the bank's industries (sheet Benchmark_grid; SBA loan-level rows are not exported)."""
    calc = Calc(wb, ctx)
    _population_lines(calc, ctx)
    pp = ctx.p.get("prepayment") or {}
    if not pp.get("available"):
        return ["Calc"]
    base = [("inh", "Y")]
    yr = lambda r: "Annual " + (f"{r['year']} ({r['months']} months, not annualized)" if r["partial"] else str(r["year"]))

    def year_lines(rows, pre, comp, label_side, trace):
        for r in rows:
            y, w = r["year"], {}
            line = f"{label_side}: {yr(r)}"
            for k, lab, kind, f in comp(y):
                w[k] = calc.row(line, pre, "", f"{label_side}; year {y}", k, lab, lab, f, None, f"H{calc.r + 1}",
                                calc._app(r, k), kind, trace)
            for k, lab, n_, d_ in (("pif_rate", "Paid-in-full rate", "pif", "opening"),
                                   ("liq_rate", "Liquidation rate", "co", "opening"),
                                   ("severity", "Loss severity", "co_amt", "co")):
                rr = calc.r + 1
                calc.row(line, pre, "", f"{label_side}; year {y}", k, lab, f"{n_} / {d_}", f"J{w[n_]}", f"J{w[d_]}",
                         f'IF(I{rr}=0,"n/a",H{rr}/I{rr})', calc._app(r, k), "ratio", trace)

    def bank_comp(y):
        return [("orig", "Originated in the year ($)", "amount", sumifs(ctx, "gross", base + [("vint", y)])),
                ("pif", "Paid in full in the year ($ original)", "amount", sumifs(ctx, "gross", base + [("pifyr", y)])),
                ("pif_n", "Paid in full in the year (#)", "count", countifs(ctx, base + [("pifyr", y)])),
                ("co", "Charged off in the year ($ original)", "amount", sumifs(ctx, "gross", base + [("coyrall", y)])),
                ("co_n", "Charged off in the year (#)", "count", countifs(ctx, base + [("coyrall", y)])),
                ("co_amt", "Gross charge-off amount in the year ($)", "amount",
                 sumifs(ctx, "coamt", base + [("coyrall", y)])),
                ("opening", "Estimated opening balance ($): originated - paid in full - charged off, before the year",
                 "amount", f"{sumifs(ctx, 'gross', base + [('vint', f'<{y}')])}-"
                           f"{sumifs(ctx, 'gross', base + [('pifyr', f'<{y}')])}-"
                           f"{sumifs(ctx, 'gross', base + [('coyrall', f'<{y}')])}")]
    year_lines(pp["lender"]["rows"], "Analysis population", bank_comp, "Bank", "PREPAY")
    for c in pp.get("cumulative", []):
        v, w = c["vintage"], {}
        for k, lab, f in (("orig", "Vintage original amount ($)", sumifs(ctx, "gross", base + [("vint", v)])),
                          ("pif", "Paid in full to date ($ original)",
                           sumifs(ctx, "gross", base + [("vint", v), ("pifyr", ">0")]))):
            w[k] = calc.row(f"Bank: vintage {v}", "Analysis population", "", f"vintage {v}", k, lab, lab, f, None,
                            f"H{calc.r + 1}", calc._app(c, k), "amount", "PREPAY")
        rr = calc.r + 1
        calc.row(f"Bank: vintage {v}", "Analysis population", "", f"vintage {v}", "cum_pif", "Cumulative prepayment",
                 "pif / orig", f"J{w['pif']}", f"J{w['orig']}", f'IF(I{rr}=0,"n/a",H{rr}/I{rr})',
                 calc._app(c, "cum_pif"), "ratio", "PREPAY")
    if pp.get("benchmark") and getattr(ctx, "release", None):
        ws = wb.create_sheet("Benchmark_grid")
        _header(ws, ["Industry", "Year", "Originated ($)", "Paid in full ($ original)", "Paid in full (#)",
                     "Charged off ($ original)", "Charged off (#)", "Gross charge-off ($)", "Loans"],
                [44, 8, 18, 18, 10, 18, 10, 18, 10])
        names = sorted({r[C.F_SECTOR] for r in ctx.rows})
        n = 0
        for name in names:
            g = ctx.release["industries"].get(name)
            if not g:
                continue
            for y in sorted({*g["orig"], *g["pif"], *g["co"]}):
                ws.append([name, y, g["orig"].get(y, 0.0), g["pif"].get(y, 0.0), g["pif_n"].get(y, 0),
                           g["co"].get(y, 0.0), g["co_n"].get(y, 0), g["co_amt"].get(y, 0.0),
                           g["orig_n"].get(y, 0)])
                n += 1
        R = lambda col: f"Benchmark_grid!${col}$2:${col}${n + 1}"     # noqa: E731

        def bench_comp(y):
            s_ = lambda col, op="": f'SUMIFS({R(col)},{R("B")},"{op}{y}")' if op else f"SUMIFS({R(col)},{R('B')},{y})"
            return [("orig", "Originated in the year ($)", "amount", s_("C")),
                    ("pif", "Paid in full in the year ($ original)", "amount", s_("D")),
                    ("pif_n", "Paid in full in the year (#)", "count", s_("E")),
                    ("co", "Charged off in the year ($ original)", "amount", s_("F")),
                    ("co_n", "Charged off in the year (#)", "count", s_("G")),
                    ("co_amt", "Gross charge-off amount in the year ($)", "amount", s_("H")),
                    ("opening", "Estimated opening balance ($): originated - paid in full - charged off, before the "
                                "year", "amount", f"{s_('C', '<')}-{s_('D', '<')}-{s_('F', '<')}")]
        year_lines(pp["benchmark"]["rows"], "SBA benchmark: all eligible SBA 7(a) loans in the bank's industries",
                   bench_comp, "SBA benchmark", "PREPAY")
    ctx.methods_extra = [
        ("prepay", "Estimated opening balance", "ChgOffs_byNAICs&ChgOffYr C:AM (balance at year-end)",
         "prior year-end + originated - charged off - paid in full (original amounts)", "-", "-",
         "Analysis population / SBA benchmark", "-", "Complete", "Client-confirmed 2026-12-06 (C-2)", "PREPAY"),
        ("pif_rate", "Paid-in-full rate", "ChgOffs CC:DM", "PIF original (year) / opening balance",
         "PIF original", "Opening balance", "as above", "-", "Complete", "C-1, C-3; includes payoffs at maturity",
         "PREPAY"),
        ("liq_rate", "Liquidation rate", "ChgOffs JW:LG", "charge-off original (year) / opening balance",
         "Charge-off original", "Opening balance", "as above", "Charge-off date, any status", "Complete", "C-5",
         "PREPAY"),
        ("severity", "Loss severity", "ChgOffs LM:MW", "gross charge-off / charge-off original", "Gross charge-off",
         "Charge-off original", "as above", "-", "Complete", "C-6", "PREPAY"),
        ("cum_pif", "Cumulative prepayment", "CumPrepayments CE:DN", "vintage PIF original / vintage original",
         "PIF original of the vintage", "Vintage original", "as above", "-", "Complete", "C-4", "PREPAY"),
        ("partial", "Partial year", "-", "as observed, not annualized", "-", "-", "-", "-", "Complete", "C-7",
         "PREPAY")]
    return ["Calc"]


BUILDERS = {"eligibility": sec_eligibility, "headline": sec_headline, "vintages": sec_vintages,
            "industries": sec_industries, "status": sec_status, "benchmark": sec_benchmark, "activity": sec_activity,
            "prepayment": sec_prepayment}


def build(section, payload, ext, rows, as_of, status_map, horizon, threshold, tabs=None, source="Dashboard",
          integrity=None, release=None):
    """Writes the download to a temporary file and returns (path, stats). The caller deletes the file after sending.
    integrity: a saved analysis's source-integrity statement (README, beside the release)."""
    if section not in BUILDERS:
        raise ValueError(f"unknown audit section {section!r}")
    if payload.get("empty"):
        raise ValueError("no loans in the analysis: nothing to audit")
    ctx = Ctx(payload, ext, rows, as_of, status_map, horizon, threshold, include_excluded=section == "eligibility")
    ctx.tabs = tabs
    ctx.section = section
    ctx.release = release                      # prepayment: the release's industry grid (webapp/prepayment.py)
    wb = Workbook(write_only=True)
    write_loans(wb, ctx)
    calc_sheets = BUILDERS[section](wb, ctx)
    write_filters(wb, ctx)
    extra = getattr(ctx, "methods_extra", [])
    write_methods(wb, section, extra, GB.HZ.is_consolidated(ctx.h))
    notes = [("Source of loan records", f"SBA 7(a) FOIA release {payload['criteria']['period']}, read now from the "
                                         "release files (the same records the application uses)")]
    if source != "Dashboard":
        notes.append(("Saved analysis", "Application values are the figures frozen when the analysis was saved. The loan "
                                        "records are read from the release the analysis was saved from, after checking "
                                        "its source files and populations (see 'Source integrity': checksum-verified, "
                                        "or NOT FULLY VERIFIABLE for analyses saved without checksums); the download "
                                        "is refused when a check fails. A FAIL would mean a calculation method changed "
                                        "since saving."))
    write_readme(wb, ctx, section, {"source": source, "notes": notes, "integrity": integrity}, calc_sheets)
    f = tempfile.NamedTemporaryFile(prefix="audit_", suffix=".xlsx", delete=False)
    f.close()
    wb.save(f.name)
    return f.name, {"loans": ctx.n, "section": section}
