"""R-17 Implied CPR by loan age (client request 2026-12-08; specification revised by the owner the same day).

Display only: derived at display time from figures the payload already holds; nothing is stored, saved, audited or
written to a workbook. No financial assumption is introduced beyond the validated / approved methodology:

  loan age k     = calendar year - vintage year (year 0 = the calendar year of first disbursement), as the static
                   pool (static_pool.py) and the loan-age curves (loan_age.py) define it;
  share s(V, k)  = vintage V's cumulative paid-in-full % through calendar year V + k, the static-pool triangle's own
                   running total (static_pool curve_pif[k], the Workbook prepayment table / curves); for the SBA
                   triangle rows, which carry the dollar cells only, the same total by loan_age.cumulative_mm / orig;
  pooled s(k)    = the approved pooled loan-age curve point (loan_age.pooled_curves via loan_age.panel for the bank,
                   benchmark_analysis.loan_age for the SBA) exactly as displayed, with its own settings (weighted
                   observed, partial year excluded, min_vintages suppression);
  Implied CPR(k) = 1 - (1 - s(k)) ^ (1 / k).

Explicit cases (a reason instead of a value, never a silent blank):
  k = 0                                   -> "no seasoning (age 0)"
  V + k = the AsOfDate's year, AsOfDate not 31 December -> "partial year — not annualized" (existing rule)
  original amount 0 / share missing       -> "no originations"
  share < 0 or > 1 (or not a number)      -> "invalid share"
  pooled curve point suppressed           -> "not shown: fewer than N contributing vintages" (approved display rule)
  share = 1                               -> 100%.
The existing prepayment indicators are carried exactly as the loan-age curves flag them: "Includes pre-2005 vintages"
(a contributing vintage V < 2005; for a single vintage row: V < 2005) and "Payoffs dated 2005 — understated" (a
contributing vintage with V + k < 2005).
"""
import math
from datetime import date

from . import loan_age as LA

FORMULA = "Implied CPR at loan age k = 1 − (1 − cumulative prepayment share at age k)^(1 / k)"
AGE_DEFINITION = ("loan age k = calendar year − vintage year (0 = the calendar year of first disbursement), as in "
                  "the static pool and the loan-age curves")
REASONS = {"no_seasoning": "no seasoning (age 0)",
           "partial_year": "partial year — not annualized",
           "no_originations": "no originations",
           "invalid_share": "invalid share",
           "suppressed": "not shown: fewer than {n} contributing vintages"}
PRE_LABEL = LA.PRE_PIF_LABEL                 # "Includes pre-2005 vintages"
WARN_LABEL = LA.PIF_2005_LABEL               # "Payoffs dated 2005 — understated"


def _as_date(x):
    if x is None or isinstance(x, date):
        return x
    return date.fromisoformat(str(x)[:10])


def partial_year(calendar_year, as_of):
    """True when calendar_year is the AsOfDate's year and the AsOfDate is not 31 December (as_of None: the last
    observed year is treated as partial)."""
    if as_of is None:
        return True
    return calendar_year == as_of.year and (as_of.month, as_of.day) != (12, 31)


SHARE_TOLERANCE = 1e-12


def cpr(share, k, orig=1.0, partial=False):
    """(implied CPR, reason code) for one cell; the CPR is None exactly when a reason is given."""
    if k <= 0:
        return None, "no_seasoning"
    if partial:
        return None, "partial_year"
    if orig is None or not orig > 0 or share is None:
        return None, "no_originations"
    if not isinstance(share, (int, float)) or not math.isfinite(share):
        return None, "invalid_share"
    # Floating-point rounding only: a share built from summed yearly percentages can land a few ulps outside [0, 1]
    # (e.g. 1.0000000000000002 for a fully paid-off vintage). Within SHARE_TOLERANCE it is the boundary value; any
    # larger excursion is a genuinely invalid share.
    if -SHARE_TOLERANCE <= share < 0:
        share = 0.0
    elif 1 < share <= 1 + SHARE_TOLERANCE:
        share = 1.0
    if share < 0 or share > 1:
        return None, "invalid_share"
    return 1.0 - (1.0 - share) ** (1.0 / k), None


def _cell(k, share, orig, partial, warn, min_vintages=None, suppressed=False):
    if suppressed:
        c, why = None, "suppressed"
    else:
        c, why = cpr(share, k, orig, partial)
    text = REASONS[why].format(n=min_vintages) if why else None
    return {"age": k, "share": share, "cpr": c, "reason": why, "reason_text": text, "warn": warn}


def vintages(sp, as_of=None):
    """Implied CPR at each observed age of each vintage of a static-pool result (static_pool.compute's dict, or the
    SBA section's {"years", "last_observed_year", "triangle"} rows), newest vintage first. k runs from 0 to the last
    observed year - V."""
    if not sp:
        return []
    as_of = _as_date(as_of)
    years, last = sp["years"], sp["last_observed_year"]
    pf = sp.get("pif_dates_from") or 2005
    rows = sp.get("vintages") if sp.get("vintages") is not None else sp.get("triangle") or []
    out = []
    for v in sorted(rows, key=lambda r: -r["year"]):
        V, orig = v["year"], v["orig_mm"]
        cells = []
        for k in range(last - V + 1):
            if "curve_pif" in v and k < len(v["curve_pif"]):
                s = v["curve_pif"][k]
            else:
                s = LA.cumulative_mm(v, years, V + k)[0] / orig if orig else None
            cells.append(_cell(k, s, orig, V + k == last and partial_year(last, as_of), V + k < pf))
        out.append({"vintage": V, "orig_mm": orig, "loans": v.get("orig_n", v.get("loans")), "pre_pif": V < pf,
                    "warn_ages": [c["age"] for c in cells if c["warn"]], "cells": cells})
    return out


def pooled(ages, flags=None, min_vintages=None, as_of=None, last_observed_year=None, pif_dates_from=2005):
    """Implied CPR at each age of a displayed pooled loan-age curve. ages: loan_age.pooled_curves()["ages"];
    flags: loan_age.panel()["flags"] (bank) or None when the ages carry the flags themselves (benchmark_analysis)."""
    as_of = _as_date(as_of)
    out = []
    for i, a in enumerate(ages):
        f = flags[i] if flags is not None else {}
        k = a["age"]
        sup = f["suppressed"] if "suppressed" in f else bool(a.get("suppressed"))
        warn = f["pif_dated_2005"] if "pif_dated_2005" in f else a.get("payoffs_dated_2005_understated",
                                                                       any(v + k < pif_dates_from for v in a["vintages"]))
        info = f["pre_pif_vintages"] if "pre_pif_vintages" in f else a.get("includes_pre_2005_vintages",
                                                                          any(v < pif_dates_from for v in a["vintages"]))
        part = last_observed_year is not None and any(v + k == last_observed_year for v in a["vintages"]) \
            and partial_year(last_observed_year, as_of)
        c = _cell(k, a["prepay_pct"], a["orig_mm"], part, warn, min_vintages, sup)
        c.update(info=info, n_vintages=a["n_vintages"], loans=a["loans"],
                 small=f.get("small_sample", a.get("below_min_loans", False)), vintages=a["vintages"])
        out.append(c)
    return out


def bank_pooled(loan_age_block, as_of=None):
    """From the bank's displayed loan-age block (app.with_loan_age -> loan_age.panel)."""
    if not loan_age_block:
        return None
    cv = loan_age_block["curves"]
    return pooled(cv["ages"], loan_age_block["flags"], loan_age_block["settings"]["min_vintages"], as_of,
                  cv["last_observed_year"], loan_age_block["pif_dates_from"])


def sba_pooled(section, as_of=None):
    """From the SBA section's displayed loan-age block (benchmark_analysis.loan_age = loan_age.panel on the SBA
    triangle, the same shape and settings as the bank's block)."""
    return bank_pooled((section or {}).get("loan_age"), as_of)


def panel(payload):
    """The display block for a payload (None when it holds no static pool): bank vintages (static_pool), bank pooled
    (loan_age, when displayed), SBA vintages and pooled (benchmark_static_pool section, when displayed)."""
    sp = payload.get("static_pool")
    if payload.get("empty") or not sp or not sp.get("vintages"):
        return None
    as_of = _as_date((payload.get("criteria") or {}).get("as_of"))
    bsp = payload.get("benchmark_static_pool")
    sba = None
    if bsp and not bsp.get("error") and bsp.get("triangle") is not None:
        sba = {"vintages": vintages(bsp, as_of or bsp.get("as_of")), "pooled": sba_pooled(bsp, as_of or bsp.get("as_of")),
               "settings_text": (bsp.get("settings_text") or {}).get("pooling"), "horizon_note": bsp.get("horizon_note")}
    la = payload.get("loan_age")
    return {"formula": FORMULA, "age_definition": AGE_DEFINITION, "as_of": as_of.isoformat() if as_of else None,
            "pif_dates_from": sp.get("pif_dates_from") or 2005, "last_observed_year": sp["last_observed_year"],
            "labels": {"pre": PRE_LABEL, "warn": WARN_LABEL}, "reasons": {k: v for k, v in REASONS.items()},
            "bank": {"vintages": vintages(sp, as_of), "pooled": bank_pooled(la, as_of),
                     "settings_text": la.get("settings_text") if la else None},
            "sba": sba}


def display_payload(payload):
    """A shallow copy of the payload with "implied_cpr" (panel) for display; the given payload is not changed. Apply
    after every other display transform (loan-age block, NAICS display copy). R-17 was approved with the 8 December
    2026 decisions, so it follows the same switch: with the kill switch (FBX_APPROVED_METHODOLOGY other than "1") the
    payload is returned unchanged."""
    from . import methodology as M
    if not M.approved():
        return payload
    p = panel(payload)
    return payload if p is None else dict(payload, implied_cpr=p)


def compare_rows(columns, top, as_of=None):
    """Compare Lenders: implied CPR of each lender's displayed pooled prepayment curve (column "_loan_age"), rows =
    age 0..top-1, one cell per lender (None = age not reached)."""
    per = [bank_pooled(c.get("_loan_age"), as_of) for c in columns]
    return [{"age": k, "cells": [p[k] if p and k < len(p) else None for p in per]} for k in range(top)]
