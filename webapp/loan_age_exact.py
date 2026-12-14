"""Cumulative prepayment, gross charge-off and default by exact loan age: FalconBridge's workbook methodology
(tabs CumPrepay_by_LoanAge and CumChgOff_by_LoanAge, reproduced independently: acceptance/exact_age/).

Definitions (one loan i; FD = FirstDisbursementDate; dates on or before the AsOfDate as published):
  age at the AsOfDate   BA = (AsOfDate - FD) / 365.25            (workbook FOIA!BA)
  age at payoff         AZ = (PaidInFullDate - FD) / 365.25        (FOIA!AZ; only with a PaidInFullDate)
  age at charge-off     BC = (ChargeOffDate - FD) / 365.25         (FOIA!BC; only with a ChargeOffDate)
For a group of loans (a vintage, an industry, the total) and a whole age k = 1, 2, ...:
  denominator D(k)            = sum GrossApproval of the group's loans with BA >= k   (only loans at least k years old;
                                younger loans do not dilute the rate)
  cumulative prepayment %     = sum GrossApproval, BA >= k and AZ <= k  / D(k)      (Tables 1-2)
  cumulative gross charge-off = sum GrossChargeOffAmount, BA >= k and BC <= k / D(k) (CumChgOff Tables 1-2)
  cumulative default %        = sum GrossApproval, BA >= k and BC <= k  / D(k)      (CumChgOff Tables 3-4)
  average (constant-equivalent) annual CPR through age k = 1 - (1 - cumulative prepayment %)^(1/k)   (Tables 5-6)
  average annual CDR through age k                       = 1 - (1 - cumulative default %)^(1/k)      (Tables 7-8)
  D(k) = 0: no value (the workbook's NA(): no loan of the group has reached age k).
Paid in full = a PaidInFullDate is present; charged off = a ChargeOffDate is present, whatever the LoanStatus (the
workbook's definition, the same as the benchmark). Charged-off loans stay in the prepayment denominator. Amounts are
original amounts (no amortization). Vintage = year of FD; a loan disbursed after the AsOfDate is a Date exception
(own row; counted in the total's loans and amount, never at any age), as is - in an FY2000-onward analysis, as in the
workbook - a loan disbursed before 1 October 1999.

Display-only indicators (they never change a figure):
  limited vintage coverage  fewer than MIN_VINTAGES vintages have loans at least k years old (the total's long ages
                            rest on a few old vintages); small sample: fewer than MIN_LOANS such loans;
  historical payoff dates   the FOIA data date every payoff before 2005 in 2005: when the earliest contributing loan's
                            age-k window ends before 1 January 2006, payoffs inside it can carry a later 2005 date and
                            fall outside the window (prepayment understated: warning); a group with loans first disbursed
                            before 2005 carries the informational note (payoff timing approximate). Charge-off dates are
                            unaffected.
The calendar-year static-pool tables, the approved calendar-year loan-age curves and Implied CPR (webapp/loan_age.py,
implied_cpr.py) and every calendar-period measure are unchanged; this module adds a separate section.
"""
from datetime import date

from . import population as POP

LABEL = "Exact loan-age methodology (FalconBridge workbook, 9 December 2026)"
MIN_VINTAGES = 5
MIN_LOANS = 10
PIF_DATES_FROM = 2005
PIF_WARN_BEFORE = date(PIF_DATES_FROM + 1, 1, 1).toordinal()
PIF_INFO_BEFORE = date(PIF_DATES_FROM, 1, 1).toordinal()
DX = "Date exceptions"
TOTAL = "Total"
MODES = ("matched", "all")
CONVENTION = ("Loan age = years from FirstDisbursementDate (days / 365.25). At age k only loans at least k years old "
              "at the as-of date count; cumulative % = original amount (or gross charge-off amount) of loans paid in full "
              "/ charged off within k years / original amount of those loans. Average annual CPR / CDR through age k = "
              "1 - (1 - cumulative %)^(1/k). Original amounts; no amortization.")
TEXTS = {
    "limited": f"Limited vintage coverage: fewer than {MIN_VINTAGES} vintages have loans this old, so the figure rests "
               "on a few, older vintages.",
    "small": f"Small sample: fewer than {MIN_LOANS} loans have reached this age.",
    "pif_warn": f"Historical payoff dates: the SBA data date every payoff before {PIF_DATES_FROM} in {PIF_DATES_FROM}. "
                f"At this age the earliest contributing loans' windows end before {PIF_DATES_FROM + 1}, so earlier "
                "payoffs can fall outside the window: cumulative prepayment is understated.",
    "pif_info": f"Includes loans first disbursed before {PIF_DATES_FROM}: the timing of their payoffs before "
                f"{PIF_DATES_FROM} is approximate (dated {PIF_DATES_FROM}); cumulative totals are complete.",
}


def vintage_key(fd_ordinal, kmax, fy2000_window):
    if kmax < 0:
        return DX                                             # disbursed after the AsOfDate (F4)
    if fy2000_window and fd_ordinal < POP.HZ.FY2000_START.toordinal():
        return DX                                             # FY2000 analysis, disbursed before 1 October 1999
    return date.fromordinal(fd_ordinal).year


class _Acc:
    __slots__ = ("loans", "orig", "n_at", "g_at", "p", "d", "a", "vmax", "min_fd")

    def __init__(self, K):
        self.loans, self.orig = 0, 0                          # amounts in integer cents: every sum is exact
        self.n_at, self.g_at = [0] * (K + 2), [0] * (K + 2)    # count / amount of loans by whole age kmax
        self.p, self.d, self.a = [0] * (K + 2), [0] * (K + 2), [0] * (K + 2)   # difference arrays over k (exact)
        self.vmax = {}                                        # vintage -> largest kmax (contributing vintages)
        self.min_fd = None

    def add(self, fd, kmax, kp, kc, g, amt, v):
        self.loans += 1
        self.orig += g
        if kmax < 1:
            return
        self.n_at[kmax] += 1
        self.g_at[kmax] += g
        if kp <= kmax:
            self.p[kp] += g
            self.p[kmax + 1] -= g
        if kc <= kmax:
            self.d[kc] += g
            self.d[kmax + 1] -= g
            self.a[kc] += amt
            self.a[kmax + 1] -= amt
        if v != DX and self.vmax.get(v, 0) < kmax:
            self.vmax[v] = kmax
        if self.min_fd is None or fd < self.min_fd:
            self.min_fd = fd

    def result(self, K):
        ages, den, n, p, d, a = [], 0, 0, 0, 0, 0
        dens, ns = [0] * (K + 2), [0] * (K + 2)
        for k in range(K, 0, -1):                              # loans at least k years old: suffix sums
            den += self.g_at[k]
            n += self.n_at[k]
            dens[k], ns[k] = den, n
        pre = self.min_fd is not None and self.min_fd < PIF_INFO_BEFORE
        for k in range(1, K + 1):
            p += self.p[k]
            d += self.d[k]
            a += self.a[k]
            if not dens[k]:
                break                                          # no loan has reached age k (nor any older age)
            D = dens[k]
            cp, cd, ca = p / D, d / D, a / D
            nv = sum(1 for m in self.vmax.values() if m >= k)
            ages.append({"age": k, "loans": ns[k], "orig": D / 100, "prepaid": p / 100, "default_orig": d / 100,
                         "gross_co": a / 100,
                         "cum_prepay": cp, "cum_default": cd, "cum_gross_co": ca,
                         "cpr": _avg(cp, k), "cdr": _avg(cd, k), "vintages": nv,
                         "limited": nv < MIN_VINTAGES, "small": ns[k] < MIN_LOANS,
                         "pif_warn": self.min_fd + POP.DAYS_PER_YEAR * k < PIF_WARN_BEFORE, "pif_info": pre})
        return {"loans": self.loans, "orig": self.orig / 100, "ages": ages}


def _avg(cum, k):
    """1 - (1 - cum)^(1/k) (workbook IFERROR(...) -> None when not defined)."""
    try:
        v = 1 - (1 - cum) ** (1 / k)
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    return v if isinstance(v, float) else None


def aggregate(table, idx=None, by=("total",), fy2000_window=False):
    """{"total": result, "vintage": {v: result}, "industry": {name: result}} for the loans `idx` of `table`
    (None = every loan). `by` names the groupings wanted; "total" is always computed."""
    rng = range(len(table)) if idx is None else idx
    K = 0
    for i in rng:
        if table.kmax[i] > K:
            K = table.kmax[i]
    tot = _Acc(K)
    vin, ind = {}, {}
    fd_, km_, kp_, kc_, g_, a_, in_ = table.fd, table.kmax, table.kp, table.kc, table.gross, table.coamt, table.ind
    want_v, want_i = "vintage" in by, "industry" in by
    for i in rng:
        fd, km = fd_[i], km_[i]
        v = vintage_key(fd, km, fy2000_window)
        args = (fd, km, kp_[i], kc_[i], g_[i], a_[i], v)
        tot.add(*args)
        if want_v:
            acc = vin.get(v)
            if acc is None:
                acc = vin[v] = _Acc(K)
            acc.add(*args)
        if want_i:
            name = table.industries[in_[i]]
            acc = ind.get(name)
            if acc is None:
                acc = ind[name] = _Acc(K)
            acc.add(*args)
    out = {"total": tot.result(K)}
    if want_v:
        out["vintage"] = {v: a.result(K) for v, a in vin.items()}
    if want_i:
        out["industry"] = {n: a.result(K) for n, a in ind.items()}
    return out


def flags_summary(ages):
    """Ages carrying each indicator (for the notes under a table)."""
    return {f: [a["age"] for a in ages if a[f]] for f in ("limited", "small", "pif_warn")} | \
           {"pif_info": bool(ages and ages[0]["pif_info"])}


MEASURES = ("cum_prepay", "cum_default", "cum_gross_co", "cpr", "cdr", "loans")


def industry_order(groups):
    """The workbook's industry row order (Table 2 and its equivalents): original amount, largest first; N/A and missing
    NAICS last; name breaks ties."""
    return sorted(groups, key=lambda n: (POP.is_na(n), -groups[n]["orig"], n))


def industry_rows(groups, measure):
    """Display rows of one measure for {industry: aggregate result} (aggregate(..., by=("industry",))): per industry its
    loans, original amount and, by age 1, 2, ..., the loans at least that old (n) and the measure (v; "loans" = n).
    Presentation only: the values are the aggregate's own."""
    if measure not in MEASURES:
        raise ValueError(f"measure must be one of {MEASURES}")
    out = []
    for name in industry_order(groups):
        g = groups[name]
        n = [a["loans"] for a in g["ages"]]
        out.append({"name": name, "loans": g["loans"], "orig": g["orig"], "n": n,
                    "v": n if measure == "loans" else [a[measure] for a in g["ages"]]})
    return out


# ---------------------------------------------------------------- sections
def lender(rows, as_of, horz=None, by=("total", "vintage")):
    """The lender's loans of the analysis (rows already in the horizon)."""
    t = POP.LoanTable.from_rows(rows, as_of)
    fy = bool(horz and horz.get("filter") and horz.get("start")
              and date.fromisoformat(horz["start"]) >= POP.HZ.FY2000_START)
    res = aggregate(t, None, by, fy2000_window=fy)
    na = [i for i, n in enumerate(t.industries) if POP.is_na(n)]
    res["na_loans"] = sum(1 for i in range(len(t)) if t.ind[i] in na)
    res["industries"] = sorted({n for n in t.industries})
    return res


def sba(table, horz, lender_industries, mode="matched", include_na=False):
    """The SBA benchmark under the lender's approval window and the chosen industries."""
    if mode not in MODES:
        raise ValueError(f"industries must be one of {MODES}")
    inds = None if mode == "all" else set(lender_industries)
    if POP.HZ.is_consolidated(horz):          # consolidated criteria (§9.12): window, segment and N/A of the analysis
        idx, dis = POP.select_criteria(table, horz, inds)
    else:
        window = POP.HZ.ordinal_window(horz) if horz else None
        idx, dis = POP.select(table, window, inds, include_na)
    res = aggregate(table, idx, ("total",))
    res["disclosure"] = dis
    return res


def describe(horz, mode, include_na, lender_na_loans):
    verb = "first disbursed" if POP.HZ.is_consolidated(horz) else "approved"
    win = ("every approval year (Full history)" if not (horz and horz.get("filter"))
           else f"loans {verb} {horz['start']} to {horz['end']} (the lender's analysis horizon)")
    if POP.HZ.is_consolidated(horz) and horz["segment"] != "total":
        win += f"; {POP.HZ.SEGMENT_LABELS[horz['segment']]} loans only (threshold ${horz['threshold']:,})"
    ind = ("the lender's industries in the analysis horizon" if mode == "matched" else "all industries")
    na = ("N/A and missing NAICS included" if include_na else "N/A and missing NAICS excluded")
    if POP.HZ.is_consolidated(horz):           # §9.12: one N/A option for the lender and the SBA benchmark
        return {"sba": f"All eligible SBA 7(a) loans: {win}; {ind}; {na}.",
                "lender": f"The lender's eligible loans meeting the same criteria: {win}; {na}"
                          + (f" ({lender_na_loans} N/A or missing NAICS loans)" if lender_na_loans else "") + "."}
    return {"sba": f"All eligible SBA 7(a) loans: {win}; {ind}; {na}.",
            "lender": "The lender's eligible loans in the analysis horizon, every industry"
                      + (f" (including {lender_na_loans} with N/A or missing NAICS)" if lender_na_loans else "") + "."}


def section(rows, as_of, horz, folder, lender_industries, mode="matched", include_na=False, progress=lambda *_: None):
    """Dashboard block: lender total and vintages, SBA total, settings and texts."""
    L = lender(rows, as_of, horz)
    inds = [n for n in lender_industries if include_na or not POP.is_na(n)]
    B = sba(POP.release_table(folder, progress), horz, inds, mode, include_na)
    return {"label": LABEL, "convention": CONVENTION, "texts": TEXTS, "min_vintages": MIN_VINTAGES,
            "min_loans": MIN_LOANS, "options": {"mode": mode, "include_na": include_na},
            "population": describe(horz, mode, include_na, L["na_loans"]),
            "lender": {"total": L["total"], "vintage": [dict(year=v, **r) for v, r in
                                                        sorted(L["vintage"].items(), key=lambda x: (x[0] == DX, x[0]))]},
            "sba": {"total": B["total"], "disclosure": B["disclosure"],
                    "industries_matched": None if mode == "all" else len(inds)}}
