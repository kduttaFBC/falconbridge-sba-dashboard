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
    """A shallow copy of the payload with "implied_cpr" (panel) and "annual_cpr" (annual()) for display; the given
    payload is not changed. Apply after every other display transform (loan-age block, NAICS display copy). R-17 was
    approved with the 8 December 2026 decisions and the Annual Implied CPR chart on 14 December 2026, so both follow
    the same switch: with the kill switch (FBX_APPROVED_METHODOLOGY other than "1") the payload is returned
    unchanged."""
    from . import methodology as M
    if not M.approved():
        return payload
    out = payload
    p = panel(payload)
    if p is not None:
        out = dict(out, implied_cpr=p)
    a = annual(payload)
    if a is not None:
        out = dict(out, annual_cpr=a)
    return out


# ---------------------------------------------------------------- Annual Implied CPR (client approval 2026-12-14)
# Presentation only. The rate IS the payload's existing annual paid-in-full rate (prepayment.rates(): original amount
# of loans paid in full in the calendar year / estimated opening balance, rules C-1 to C-3, C-7), for the bank and the
# industry-matched SBA benchmark exactly as payload["prepayment"] holds them (the analysis's centralized criteria). Nothing
# is recalculated, no SBA data is read, and nothing is stored, saved, audited or written to a workbook. This block only
# selects the latest ANNUAL_YEARS calendar years and words the comparison: every difference and change below is computed
# from the rates as displayed (percent, two decimals, half-up), so a tooltip's figures always add up on the page.
# C-9 / U-2 (past-maturity payoffs) are not implemented: the rule set is the paid-in-full rate's.
ANNUAL_YEARS = 10
ANNUAL_TITLE = "Annual Implied CPR"
ANNUAL_DISCLOSURE = (
    "Annual Implied CPR is an estimated CPR proxy based on original loan amounts: the original amount of loans paid in "
    "full during the calendar year ÷ the estimated outstanding balance at the start of that year (prior year-end "
    "balance of original amounts: loans disbursed, less loans paid in full or charged off). Actual outstanding "
    "principal balances and scheduled principal payments are not in the SBA FOIA data, so it is not a conventional "
    "CPR.",
    "It is numerically equivalent to the paid-in-full rate shown below (the same approved calculation) and follows the "
    "same rules: every payoff counts, including payoffs at or after maturity; a loan disbursed and paid off in the same "
    "year counts in that year's payoffs but in no starting balance; a loan with no recorded payoff or charge-off stays "
    "in the balance.",
    "The bank and the industry-matched SBA benchmark use identical selection criteria and the same calculation; years are "
    "calendar years of the payoff, whatever the loan's origination year.")
MINUS = "\u2212"
MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December")


def _shown(rate):
    """A rate as the displayed percentage (two decimals, half-up) as a Decimal; None stays None."""
    from decimal import ROUND_HALF_UP, Decimal
    if rate is None:
        return None
    return (Decimal(repr(rate)) * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _pc(d):
    return f"{d:.2f}%"


def _pts(d):
    a = abs(d)
    return f"{a:.2f} percentage point" + ("" if a == 1 else "s")


def _change(who, now, before, prev_year):
    if now == before:
        return f"{who} was unchanged at {_pc(now)}"
    return f"{who} {'rose' if now > before else 'fell'} by {_pts(now - before)} (from {_pc(before)} in {prev_year})"


def annual(payload):
    """The Annual Implied CPR display block for a payload, or None (no prepayment section, or none available)."""
    pp = payload.get("prepayment") if not payload.get("empty") else None
    if not pp or not pp.get("available") or not (pp.get("lender") or {}).get("rows"):
        return None
    rows = pp["lender"]["rows"]
    bench = pp.get("benchmark")
    brow = {r["year"]: r for r in bench["rows"]} if bench else {}
    lrow = {r["year"]: r for r in rows}
    as_of = _as_date(pp.get("as_of"))
    last = rows[-1]["year"]
    shown = [r for r in rows if r["year"] > last - ANNUAL_YEARS]
    years = []
    for r in shown:
        y, part, mo = r["year"], bool(r.get("partial")), r.get("months")
        span = f"January to {MONTH_NAMES[mo - 1]} {y}" if part and mo else str(y)
        label = f"{y} (Jan–{MONTH_NAMES[mo - 1][:3]})" if part and mo else str(y)
        b = _shown(r.get("pif_rate"))
        s = _shown(brow[y].get("pif_rate")) if y in brow else None
        diff = b - s if b is not None and s is not None else None
        sent, tip = [], []
        if b is None:
            sent.append(f"In {span}, the bank had no estimated outstanding balance at the start of the year, so no rate "
                        "is shown." + (f" The industry-matched SBA benchmark's Annual Implied CPR was {_pc(s)}."
                                       if s is not None else ""))
        elif s is None:
            sent.append(f"In {span}, the bank's Annual Implied CPR was {_pc(b)}. No SBA benchmark figure is available "
                        "for this selection.")
        elif diff == 0:
            sent.append(f"In {span}, the bank's Annual Implied CPR was {_pc(b)}, the same as the industry-matched SBA "
                        "benchmark.")
        else:
            sent.append(f"In {span}, the bank's Annual Implied CPR was {_pc(b)}, compared with {_pc(s)} for the "
                        f"industry-matched SBA benchmark: {_pts(diff)} {'higher' if diff > 0 else 'lower'}.")
        if diff is not None:
            tip.append("Difference: " + ("none (the same rate)" if diff == 0 else
                                         f"{'+' if diff > 0 else MINUS}{abs(diff):.2f} percentage points "
                                         f"(bank {'higher' if diff > 0 else 'lower'})"))
        prev, cb, cs = None, None, None
        if part:
            sent.append(f"{y} covers {mo} month{'s' if mo != 1 else ''}, through {as_of:%B} {as_of.day}, {y}, and is "
                        f"not annualized, so it is not compared with {y - 1}."
                        + (f" The bank and the SBA benchmark cover the same {mo} months." if diff is not None else ""))
            tip.append(f"Change from {y - 1}: not compared (partial year, {mo} months, not annualized)")
        else:
            p = lrow.get(y - 1)
            if p is not None and not p.get("partial"):
                prev = y - 1
                pb = _shown(p.get("pif_rate"))
                ps = _shown(brow[prev].get("pif_rate")) if prev in brow else None
                cb = b - pb if b is not None and pb is not None else None
                cs = s - ps if s is not None and ps is not None else None
                parts = ([_change("the bank's rate", b, pb, prev)] if cb is not None else []) + \
                        ([_change("the SBA benchmark's", s, ps, prev)] if cs is not None else [])
                if parts:
                    sent.append(f"Compared with {prev}, " + " and ".join(parts) + ".")
                if b is not None and pb is None:
                    sent.append(f"No comparison with {prev}: the bank has no figure for that year.")
                fmt = lambda c: "–" if c is None else ("no change" if c == 0 else  # noqa: E731
                                                            f"{'+' if c > 0 else MINUS}{abs(c):.2f} pts")
                tip.append(f"Change from {prev}: bank {fmt(cb)}" + (f", SBA {fmt(cs)}" if bench else ""))
            else:
                sent.append(f"No comparison with {y - 1}: the bank has no figure for that year.")
        if r.get("pif_dates_caveat"):
            sent.append("Payoff dates before 2006 are incomplete in the SBA data, so this year's rate is not reliable.")
        years.append({"year": y, "label": label, "partial": part, "months": mo, "bank": r.get("pif_rate"),
                      "sba": brow[y].get("pif_rate") if y in brow else None,
                      "bank_text": _pc(b) if b is not None else "no rate", "sba_text": _pc(s) if s is not None else
                      ("no rate" if bench else "not available"),
                      "diff_pp": float(diff) if diff is not None else None, "prev_year": prev,
                      "bank_change_pp": float(cb) if cb is not None else None,
                      "sba_change_pp": float(cs) if cs is not None else None,
                      "pif_dates_caveat": bool(r.get("pif_dates_caveat")), "tooltip": tip, "sentences": sent})
    notes = list(ANNUAL_DISCLOSURE)
    pt = [x for x in years if x["partial"]]
    if pt:
        x = pt[-1]
        notes.append(f"{x['label']}: a partial reporting year ({x['months']} months, through {as_of:%B} {as_of.day}, "
                     f"{x['year']}), shown as observed and not annualized; it is not comparable with full years.")
    if not bench:
        notes.append("SBA benchmark: " + (pp.get("benchmark_note") or "not available for this selection."))
    full = [x["year"] for x in years if not x["partial"]]
    return {"title": ANNUAL_TITLE, "years": years, "first": years[0]["year"], "last": years[-1]["year"],
            "n_years": ANNUAL_YEARS, "default_year": full[-1] if full else years[-1]["year"],
            "benchmark": bool(bench), "notes": notes,
            "source": "Paid-in-full rate (prepayment.rates), bank and industry-matched SBA benchmark, as calculated "
                      "for this analysis"}


def compare_rows(columns, top, as_of=None):
    """Compare Lenders: implied CPR of each lender's displayed pooled prepayment curve (column "_loan_age"), rows =
    age 0..top-1, one cell per lender (None = age not reached)."""
    per = [bank_pooled(c.get("_loan_age"), as_of) for c in columns]
    return [{"age": k, "cells": [p[k] if p and k < len(p) else None for p in per]} for k in range(top)]
