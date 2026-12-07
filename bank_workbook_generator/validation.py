"""Expected values for the workbook's Validation sheet, recomputed in Python from the eligible FOIA rows.

Each expected value follows the definition of the template formula in that cell (FinWise template, with the
approved changes made by template_populator):
  FOIA!AX  status group = Lookup!J:K applied to LoanStatus      FOIA!AO  year of FirstDisbursementDate
  FOIA!AV  maturity flag = TRUE for every loan (FOIA!AW1 = "No") FOIA!AT  DATEDIF(FirstDisbursementDate, as-of, "m")
All amounts are ORIGINAL approval amounts (GrossApproval, SBAGuaranteedApproval) or gross charge-offs.
"""
from openpyxl.utils import column_index_from_string as CI, get_column_letter as L

import config as C
from source_data import parse_date

USD, PCT, NUM, INT, DATE = "#,##0.00", "0.0000%", "0.0000", "#,##0", "yyyy-mm-dd"
PS = C.SH_SUMMARY


def _f(r, field):
    v = r[field].strip()
    return float(v) if v else 0.0


def _months(d0, d1):
    """Excel DATEDIF(d0, d1, "m"): complete months."""
    n = (d1.year - d0.year) * 12 + d1.month - d0.month
    return n - 1 if d1.day < d0.day else n


AGE_VALID, AGE_FUTURE, AGE_MISSING, AGE_INVALID = "valid", "after reporting date", "missing date", "invalid date"


def age_status(row, as_of):
    """(status, months) of one loan's age at the AsOfDate (F1). Only a FirstDisbursementDate on or before the AsOfDate
    gives a valid age (0 months is a valid age: disbursed within the last month). A date after the AsOfDate, a blank
    date and an unreadable date have no valid age; they are never counted as 0. The source value is not changed."""
    text = (row.get(C.F_FIRST_DISBURSEMENT) or "").strip()
    if not text:
        return AGE_MISSING, None
    try:
        d = parse_date(text)
    except (ValueError, TypeError, IndexError):
        return AGE_INVALID, None
    if d > as_of:
        return AGE_FUTURE, None
    return AGE_VALID, _months(d, as_of)


class Group:
    """Template column definitions K..W for one set of loans."""

    def __init__(self, rows, status_map, as_of):
        self.rows = rows
        ax = lambda r: status_map[r[C.F_LOAN_STATUS].strip()]
        self.orig = [r for r in rows if ax(r) != "COMMIT"]
        self.active = [r for r in rows if ax(r) == "EXEMPT"]
        self.chgoff = [r for r in rows if ax(r) == "CHGOFF"]
        self.K, self.L, self.R = len(self.orig), len(self.active), len(self.chgoff)
        self.M = sum(_f(r, "GrossApproval") for r in self.orig)
        self.P = sum(_f(r, "GrossApproval") for r in self.active)
        # F2: average age over active loans with a VALID age; excluded loans are counted by reason (F1)
        ages = [age_status(r, as_of) for r in self.active]
        self.L_age = sum(1 for s, _ in ages if s == AGE_VALID)
        self.age = sum(m for s, m in ages if s == AGE_VALID)
        self.age_excluded = {k: sum(1 for s, _ in ages if s == k) for k in (AGE_FUTURE, AGE_MISSING, AGE_INVALID)}
        self.co_orig = sum(_f(r, "GrossApproval") for r in self.chgoff)
        self.co_amt = sum(_f(r, "GrossChargeOffAmount") for r in self.chgoff)
        self.raw = lambda status: sum(_f(r, "GrossApproval") for r in rows if r[C.F_LOAN_STATUS].strip() == status)


def build_checks(rows, as_of, ps_info, status_map):
    unknown = sorted({r[C.F_LOAN_STATUS].strip() for r in rows} - set(status_map))
    if unknown:
        raise RuntimeError(f"LoanStatus values {unknown} are not in the template's Lookup table (FOIA!AX would be #N/A).")
    checks = []
    add = lambda sec, label, ref, fields, exp, fmt: checks.append((sec, label, ref, fields, exp, fmt))
    allg = Group(rows, status_map, as_of)

    # --- population and identity
    sec = "Population"
    add(sec, "Eligible loans written to the FOIA tab", "=COUNTA(FOIA!$AS:$AS)-1", "all rows (FOIA!AS = BankName & BankState)",
        len(rows), INT)
    add(sec, "FOIA rows belonging to the selected bank", f"=COUNTIF(FOIA!$AS:$AS,{PS}!$K$2)", "BankName, BankState",
        len(rows), INT)
    add(sec, "Latest AsOfDate in the FOIA tab", "=MAX(FOIA!$A:$A)", "AsOfDate", as_of, DATE)
    add(sec, "Earliest AsOfDate in the FOIA tab", "=MIN(FOIA!$A:$A)", "AsOfDate", as_of, DATE)

    # --- PerformanceSummary row 6 (whole eligible population)
    sec, ref = "PerformanceSummary total (row 6)", lambda c: f"{PS}!{c}6"
    g = allg
    add(sec, "# of Loans Orig.", ref("K"), "LoanStatus (via Lookup)", g.K, INT)
    add(sec, "Est. # of Loans Outstanding (active, original-amount basis)", ref("L"), "LoanStatus = EXEMPT", g.L, INT)
    add(sec, "Orig. Bal. ($) - original GrossApproval", ref("M"), "GrossApproval", g.M, USD)
    add(sec, "Average Balance ($) - original", ref("O"), "GrossApproval", g.M / g.K if g.K else "", USD)
    add(sec, "Est. Orig. Bal. of loans Outstanding ($) - ORIGINAL amount, not a balance", ref("P"),
        "GrossApproval, LoanStatus = EXEMPT", g.P, USD)
    add(sec, "Avg. Loan Age (mths) - active loans with a valid age", ref("Q"), "FirstDisbursementDate, AsOfDate",
        g.age / g.L_age if g.L_age else "n/a", NUM)
    add(sec, "# of Loans Defaulted", ref("R"), "LoanStatus = CHGOFF", g.R, INT)
    add(sec, "% Cum. Defaulted", ref("S"), "GrossApproval of CHGOFF loans / Orig. Bal.", g.co_orig / g.M if g.M else "", PCT)
    add(sec, "% Cum. Loss", ref("U"), "GrossChargeOffAmount / Orig. Bal.", g.co_amt / g.M if g.M else "", PCT)
    add(sec, "% Loss Severity", ref("T"), "GrossChargeOffAmount / GrossApproval of CHGOFF loans",
        g.co_amt / g.co_orig if g.co_amt else "", PCT)
    add(sec, "LIQUID (%)", ref("V"), "LoanStatus = LIQUID", g.raw("LIQUID") / g.M if g.M else "", PCT)
    add(sec, "PURCH(NOT C/O) (%)", ref("W"), "LoanStatus = PURCH(NOT C/O)", g.raw("PURCH(NOT C/O)") / g.M if g.M else "", PCT)

    # --- subprogram rows
    for name, r in ps_info["subprogram_row_map"].items():
        g = Group([x for x in rows if x[C.F_SUBPROGRAM] == name], status_map, as_of)
        _row_checks(add, f"Subprogram: {name}", r, g, "Subprogram")

    # --- vintage rows (year of FirstDisbursementDate, disbursed on or before the AsOfDate - F4)
    fd = lambda x: parse_date(x[C.F_FIRST_DISBURSEMENT])                # noqa: E731
    valid = [x for x in rows if fd(x) <= as_of]
    late = [x for x in rows if fd(x) > as_of]
    for year, r in ps_info["year_rows"].items():
        g = Group([x for x in valid if fd(x).year == year], status_map, as_of)
        _row_checks(add, f"Vintage {year}", r, g, "FirstDisbursementDate (year), on or before the AsOfDate", short=True,
                    vintage=True)
    if "date_exception_row" in ps_info:
        _row_checks(add, "Date exceptions row (disbursed after the AsOfDate)", ps_info["date_exception_row"],
                    Group(late, status_map, as_of), "FirstDisbursementDate after the AsOfDate", short=True, vintage=True)
    r = ps_info["vintage_total_row"]
    g = Group([x for x in valid if 2019 <= fd(x).year <= 2026], status_map, as_of)
    _row_checks(add, "Vintage 2019-2026 totals (template's fixed window)", r, g, "FirstDisbursementDate (year)", short=True)
    if "date_controls" in ps_info:
        reconciliation_checks(add, rows, as_of, ps_info, allg, status_map)

    # --- sector rows
    for name, r in ps_info["sector_rows"].items():
        g = Group([x for x in rows if x[C.F_SECTOR] == name], status_map, as_of)
        _row_checks(add, f"Sector: {name}", r, g, "NaicsDescription", short=True)

    # --- supporting reconciliation of original amounts (not part of the FinWise layout)
    sec = "Original amounts (supporting; NOT balances)"
    gross = sum(_f(x, "GrossApproval") for x in rows)
    guar = sum(_f(x, "SBAGuaranteedApproval") for x in rows)
    a_gross = sum(_f(x, "GrossApproval") for x in allg.active)
    a_guar = sum(_f(x, "SBAGuaranteedApproval") for x in allg.active)
    add(sec, "Eligible loans: original gross approval ($)", "=SUM(FOIA!$O:$O)", "GrossApproval", gross, USD)
    add(sec, "Eligible loans: original SBA-guaranteed approval ($)", "=SUM(FOIA!$P:$P)", "SBAGuaranteedApproval", guar, USD)
    add(sec, "Eligible loans: original unguaranteed approval ($) = gross - guaranteed", "=SUM(FOIA!$O:$O)-SUM(FOIA!$P:$P)",
        "GrossApproval, SBAGuaranteedApproval", gross - guar, USD)
    add(sec, "Active (EXEMPT) loans: original gross approval ($)", '=SUMIFS(FOIA!$O:$O,FOIA!$AX:$AX,"EXEMPT")',
        "GrossApproval, LoanStatus", a_gross, USD)
    add(sec, "Active (EXEMPT) loans: original SBA-guaranteed approval ($)", '=SUMIFS(FOIA!$P:$P,FOIA!$AX:$AX,"EXEMPT")',
        "SBAGuaranteedApproval, LoanStatus", a_guar, USD)
    add(sec, "Active (EXEMPT) loans: original unguaranteed approval ($) - an upper bound, not a retained balance",
        '=SUMIFS(FOIA!$O:$O,FOIA!$AX:$AX,"EXEMPT")-SUMIFS(FOIA!$P:$P,FOIA!$AX:$AX,"EXEMPT")',
        "GrossApproval, SBAGuaranteedApproval, LoanStatus", a_gross - a_guar, USD)
    add(sec, "Charged-off loans: gross charge-off amount ($, both portions)", '=SUMIFS(FOIA!$AL:$AL,FOIA!$AX:$AX,"CHGOFF")',
        "GrossChargeOffAmount, LoanStatus", allg.co_amt, USD)
    return checks


AS_OF_CELL = "FOIA!$AW$2"


def reconciliation_checks(add, rows, as_of, ps_info, allg, status_map):
    """F5: every additive measure of every year grid - year rows / columns plus the Date exceptions row / column -
    against the complete total recomputed in Python from the loan rows (not from the grid formulas). A difference means
    a record is missing from, or counted twice in, the grids. Source data-quality exceptions are not failures here:
    they are placed in the Date exceptions rows and columns and reported on Data_Quality_Exceptions."""
    sec = "Reconciliation (F5): year rows / columns + Date exceptions = complete total"
    yr = ps_info["year_rows"]
    f, dx = min(yr.values()), ps_info["date_exception_row"]
    rng = lambda c: f"{c}{f}:{c}{dx}"                                    # noqa: E731
    has = lambda r, k: bool((r.get(k) or "").strip())                      # noqa: E731
    late = [x for x in rows if parse_date(x[C.F_FIRST_DISBURSEMENT]) > as_of]
    PS_ = PS
    add(sec, "PerformanceSummary: # of Loans Orig. (vintage rows + Date exceptions)", f"=SUM({PS_}!{rng('K')})",
        "FirstDisbursementDate, LoanStatus", allg.K, INT)
    add(sec, "PerformanceSummary: Est. # of Loans Outstanding", f"=SUM({PS_}!{rng('L')})", "LoanStatus", allg.L, INT)
    add(sec, "PerformanceSummary: Orig. Bal. ($)", f"=SUM({PS_}!{rng('M')})", "GrossApproval", allg.M, USD)
    add(sec, "PerformanceSummary: Est. Orig. Bal. of loans Outstanding ($)", f"=SUM({PS_}!{rng('P')})",
        "GrossApproval, LoanStatus", allg.P, USD)
    add(sec, "PerformanceSummary: # of Loans Defaulted", f"=SUM({PS_}!{rng('R')})", "LoanStatus", allg.R, INT)
    add(sec, "PerformanceSummary: original amount of defaulted loans ($) = sum of % Cum. Defaulted x Orig. Bal.",
        f"=SUMPRODUCT({PS_}!{rng('S')},{PS_}!{rng('M')})", "GrossApproval, LoanStatus", allg.co_orig, USD)
    add(sec, "PerformanceSummary: gross charge-off amount ($) = sum of % Cum. Loss x Orig. Bal.",
        f"=SUMPRODUCT({PS_}!{rng('U')},{PS_}!{rng('M')})", "GrossChargeOffAmount", allg.co_amt, USD)
    add(sec, "PerformanceSummary: PURCH(NOT C/O) original amount ($) = sum of PURCH (%) x Orig. Bal.",
        f"=SUMPRODUCT({PS_}!{rng('W')},{PS_}!{rng('M')})", "GrossApproval, LoanStatus", allg.raw("PURCH(NOT C/O)"), USD)
    add(sec, "PerformanceSummary: Date exceptions row = loans disbursed after the AsOfDate (classification A)",
        f"={PS_}!K{dx}", "FirstDisbursementDate, AsOfDate", len(late), INT)
    gross = lambda xs: sum(_f(x, "GrossApproval") for x in xs)            # noqa: E731
    co_amt = lambda xs: sum(_f(x, "GrossChargeOffAmount") for x in xs)    # noqa: E731
    pif_rows = [x for x in rows if has(x, "PaidInFullDate")]
    co_rows = [x for x in rows if has(x, "ChargeOffDate")]
    # Records with VALID dates in years before a grid's first year are not in that grid (template limitation, disclosed
    # in Generation_Info). They are added back as an explicit, separately labelled term computed from the FOIA tab, so
    # each check reconciles to the complete total without hiding the template's coverage limit.
    first = C.TEMPLATE_HIDDEN_TAB_FIRST_YEAR                              # 1991 (ChgOffs grids start at 1990)
    ok, late_fd = f'FOIA!$S:$S,"<="&{AS_OF_CELL}', f'FOIA!$S:$S,">"&{AS_OF_CELL}'
    pre_v = lambda amt, extra="": f'SUMIFS({amt},FOIA!$AO:$AO,"<{first}"{extra})'   # noqa: E731
    cov = "ChargeOffsByVintage"
    add(sec, f"{cov}: origination ($mm x 1e6), vintage rows + Date exceptions row + vintages before {first}",
        f"=SUM({cov}!E6:E42)*1000000+{pre_v('FOIA!$O:$O')}", "GrossApproval", gross(rows), USD)
    for (a, b, dx_row), amt, yr, dt, what, exp in (
            (("G6", "AQ42", 42), "FOIA!$O:$O", "FOIA!$AP:$AP", "FOIA!$AJ:$AJ", "paid-in-full original amount", gross(pif_rows)),
            (("G49", "AQ85", 85), "FOIA!$AL:$AL", "FOIA!$AQ:$AQ", "FOIA!$AK:$AK", "gross charge-off amount", co_amt(co_rows))):
        outside = (pre_v(amt, "," + dt + ',">0"') +                         # vintages before the first year
                   f'+SUMIFS({amt},FOIA!$AO:$AO,">={first}",{ok},{yr},"<{first}")'   # events before the first year
                   f'+SUMIFS({amt},{late_fd},{yr},"<{first}")')               # (disbursed after the AsOfDate)
        add(sec, f"{cov}: {what}, year columns + Date exceptions row and column + years before {first}",
            f"=SUM({cov}!{a}:{b})*1000000+{outside}", "PaidInFullDate / ChargeOffDate", exp, USD)
    dc = ps_info["date_controls"]
    for sheet, blocks in (("OrigAmt_ChgOffs_byNAICs&Vintage",
                           (("E", "AN", "DP", "gross charge-off amount", co_amt(rows), pre_v("FOIA!$AL:$AL")),
                            ("AR", "CA", "DQ", "origination volume", gross(rows), pre_v("FOIA!$O:$O")))),
                          ("CumPrepayments",
                           (("E", "AN", "DP", "prepayments (status P I F)",
                             gross([x for x in rows if status_map[x[C.F_LOAN_STATUS].strip()] == "P I F"]),
                             pre_v("FOIA!$O:$O", ',FOIA!$AX:$AX,"P I F"')),
                            ("AR", "CA", "DQ", "origination volume", gross(rows), pre_v("FOIA!$O:$O"))))):
        n = dc[sheet]["rows"]
        for a, b, x, what, exp, outside in blocks:
            q = f"'{sheet}'"
            add(sec, f"{sheet}: {what}, vintage columns + Date exceptions column + vintages before {first}",
                f"=SUM({q}!{a}5:{b}{4 + n})+SUM({q}!{x}5:{x}{4 + n})+{outside}", "GrossApproval / GrossChargeOffAmount",
                exp, USD)
    sheet, q = "ChgOffs_byNAICs&ChgOffYr", "'ChgOffs_byNAICs&ChgOffYr'"
    cols, n = dc[sheet]["date_exception_columns"], dc[sheet]["rows"]
    last = 3 + n
    g0 = first - 1                                                       # ChgOffs year columns start at 1990
    for (a, b, x), what, exp, fmt, fn, amt, yr, dt in (
            (("AP", "BZ", cols[1]), "paid-in-full original amount", gross(pif_rows), USD, "SUMIFS", "FOIA!$O:$O,", "FOIA!$AP:$AP", "FOIA!$AJ:$AJ"),
            (("DR", "FB", cols[2]), "paid-in-full loan count", len(pif_rows), INT, "COUNTIFS", "", "FOIA!$AP:$AP", "FOIA!$AJ:$AJ"),
            (("FG", "GQ", cols[3]), "charged-off loans: original amount", gross(co_rows), USD, "SUMIFS", "FOIA!$O:$O,", "FOIA!$AQ:$AQ", "FOIA!$AK:$AK"),
            (("GT", "ID", cols[4]), "gross charge-off amount", co_amt(co_rows), USD, "SUMIFS", "FOIA!$AL:$AL,", "FOIA!$AQ:$AQ", "FOIA!$AK:$AK"),
            (("IG", "JQ", cols[5]), "charged-off loan count", len(co_rows), INT, "COUNTIFS", "", "FOIA!$AQ:$AQ", "FOIA!$AK:$AK")):
        outside = f'{fn}({amt}{yr},"<{g0}",{ok},{dt},"<="&{AS_OF_CELL})'      # valid events before 1990
        add(sec, f"{sheet}: {what}, year columns + Date exceptions column + years before {g0}",
            f"=SUM({q}!{a}4:{b}{last})+SUM({q}!{x}4:{x}{last})+{outside}", "PaidInFullDate / ChargeOffDate", exp, fmt)
    add(sec, f"{sheet}: originations disbursed after the AsOfDate (Date exceptions column)",
        f"=SUM({q}!{cols[0]}4:{cols[0]}{last})", "FirstDisbursementDate, AsOfDate", gross(late), USD)


def _row_checks(add, sec, r, g, fields, short=False, vintage=False):
    ref = lambda c: f"{PS}!{c}{r}"
    add(sec, "# of Loans Orig.", ref("K"), f"{fields}, LoanStatus", g.K, INT)
    add(sec, "Est. # of Loans Outstanding", ref("L"), f"{fields}, LoanStatus = EXEMPT", g.L, INT)
    add(sec, "Orig. Bal. ($)", ref("M"), f"{fields}, GrossApproval", g.M, USD)
    add(sec, "Est. Orig. Bal. of loans Outstanding ($, original)", ref("P"), f"{fields}, GrossApproval, EXEMPT", g.P, USD)
    add(sec, "# of Loans Defaulted", ref("R"), f"{fields}, LoanStatus = CHGOFF", g.R, INT)
    if not short and g.M:       # the template divides by Orig. Bal. without a guard
        add(sec, "% Cum. Loss", ref("U"), f"{fields}, GrossChargeOffAmount", g.co_amt / g.M, PCT)
    if vintage and g.M:         # P-03: vintage rows (IFERROR-guarded) - % Cum. Loss and LIQUID (%) both checked
        add(sec, "% Cum. Loss", ref("U"), f"{fields}, GrossChargeOffAmount", g.co_amt / g.M, PCT)
        add(sec, "LIQUID (%)", ref("V"), f"{fields}, LoanStatus = LIQUID", g.raw("LIQUID") / g.M, PCT)


def benchmark_checks(ps_info, tabs, totals):
    """Industry-matched SBA benchmark (PRELIMINARY): PerformanceSummary benchmark totals against sums of the hidden
    Combined_* tables, and the Combined_Sector table against the whole benchmark population. Checks that the
    template formulas are wired to the right rows; the independent recomputation from the FOIA CSVs is in
    acceptance/benchmark/reproduce_benchmark.py."""
    from benchmark import GROUPS
    checks = []
    add = lambda sec, label, ref, fields, exp, fmt: checks.append((sec, label, ref, fields, exp, fmt))
    r20 = ps_info["benchmark_rows"]["vintage_header"]
    sec = "Benchmark population (PRELIMINARY)"
    add(sec, "SBA loans in benchmark population = row 5", f"{PS}!X5", "FY2000+ loans, not CANCLD, disbursed", totals[0], INT)
    add(sec, "Original GrossApproval of benchmark population = row 5", f"{PS}!Y5", "GrossApproval", totals[1], USD)
    add(sec, "Combined_Sector: loans over all industries", "=SUM(Combined_Sector!H4:H100000)", "NaicsDescription",
        totals[0], INT)
    add(sec, "Combined_Sector: original GrossApproval over all industries", "=SUM(Combined_Sector!N4:N100000)",
        "GrossApproval", totals[1], USD)
    for (sfx, _), base in zip(GROUPS, ("X", "AJ", "AV", "BH", "BT")):
        c = lambda i: L(CI(base) + i)
        group = sfx.strip("_") or "All SBA 7(a)"
        last_y = max(y for y in ps_info["years"])
        vint = [tabs[sfx]["vintage"].get(y, [0] * 10) for y in range(1999, last_y + 1)] + \
            [tabs[sfx]["vintage"].get("Date exceptions", [0] * 10)]
        for row, label, src in ((6, "row 6 (lender's industries, all vintages)",
                                 [tabs[sfx]["sector"][s] for s in ps_info["sector_rows"]]),
                                (r20, f"row {r20} (vintages 1999-{last_y} and Date exceptions, lender's industries)",
                                 vint)):
            s = [sum(v[i] for v in src) for i in range(10)]
            sec = f"Benchmark {group}: {label}"
            add(sec, "# of Loans Orig.", f"{PS}!{c(0)}{row}", "Combined_*!H", s[0], INT)
            add(sec, "Orig. Bal. ($) - original GrossApproval", f"{PS}!{c(1)}{row}", "Combined_*!N", s[3], USD)
            add(sec, "Est. # of Loans Outstanding (no PIF / charge-off date)", f"{PS}!{c(4)}{row}", "Combined_*!I", s[1], INT)
            add(sec, "Est. Orig. Bal. of loans Outstanding - ORIGINAL amount", f"{PS}!{c(5)}{row}", "Combined_*!O", s[4], USD)
            add(sec, "# of Loans Defaulted (ChargeOffDate present)", f"{PS}!{c(6)}{row}", "Combined_*!K", s[2], INT)
            add(sec, "% Cum. Defaulted", f"{PS}!{c(7)}{row}", "Combined_*!Q / N", s[5] / s[3] if s[3] else "n/a", PCT)
        # F5: vintage total (incl. Date exceptions) + vintages before 1999 = all vintages (row 6)
        sfx_name = f"Combined_Vintage{sfx}"
        s6 = [sum(v[i] for v in [tabs[sfx]["sector"][x] for x in ps_info["sector_rows"]]) for i in range(10)]
        for off, mi, what in ((0, 0, "loans"), (1, 3, "original GrossApproval"), (4, 1, "outstanding loans"),
                              (5, 4, "original amount of outstanding loans"), (6, 2, "defaulted loans")):
            col_letter = {0: "H", 3: "N", 1: "I", 4: "O", 2: "K"}[mi]
            add(f"Reconciliation (F5): benchmark {group} vintage block + Date exceptions + vintages before 1999 = row 6",
                what, f"={PS}!{c(off)}{r20}+SUMIFS('{sfx_name}'!${col_letter}:${col_letter},'{sfx_name}'!$G:$G,\"<1999\")",
                "Combined_*", s6[mi],
                INT if mi in (0, 1, 2) else USD)
    return checks
