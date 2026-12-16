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


def display_payload(payload, annual_population=None, annual_unavailable=None):
    """A shallow copy of the payload with "implied_cpr" (panel) and "annual_cpr" (annual()) for display; the given
    payload is not changed. Apply after every other display transform (loan-age block, NAICS display copy). R-17 was
    approved with the 8 December 2026 decisions and the Annual Implied CPR chart on 14 December 2026, so both follow
    the same switch: with the kill switch (FBX_APPROVED_METHODOLOGY other than "1") the payload is returned
    unchanged.
    annual_population: the graph's fixed full-history prepayment section (analysis.annual_cpr_population, rule C-10).
    Without it, the payload's own prepayment section is used only when the analysis horizon applies no window (Full
    history: the same population); under a filtering horizon the graph is then omitted, with annual_unavailable (a
    reason) shown instead when given - never the horizon cohort's rates."""
    from . import methodology as M
    if not M.approved():
        return payload
    out = payload
    p = panel(payload)
    if p is not None:
        out = dict(out, implied_cpr=p)
    hz = (payload.get("criteria") or {}).get("horizon") or {}
    pop = annual_population if annual_population is not None else (
        None if hz.get("filter") else payload.get("prepayment"))
    a = annual(pop, hz, empty=payload.get("empty")) if pop is not None else None
    if a is not None:
        out = dict(out, annual_cpr=a)
    elif annual_unavailable and not payload.get("empty"):
        out = dict(out, annual_cpr={"unavailable": annual_unavailable, "title": ANNUAL_TITLE})
    return out


# ---------------------------------------------------------------- Annual Implied CPR (client approval 2026-12-14)
# The rate IS the approved annual paid-in-full rate (prepayment.rates(): original amount of loans paid in full in the
# calendar year / estimated opening balance, rules C-1 to C-3, C-7), bank and industry-matched SBA benchmark, of the
# graph's FIXED population (rule C-10, client approval 14 December 2026): the lender's full available history under the
# analysis's segment / threshold / N/A criteria, with no horizon window (analysis.annual_cpr_population, the unchanged
# prepayment() calculation). The analysis horizon selects only the calendar years displayed, so a year's rate is the same
# under every horizon. Average Implied CPR (client requirement 15 December 2026, rule C-11; replaces the Cumulative Implied
# CPR of 14 December) = 1 - [product(1 - annual rate)]^(1/N) over the N COMPLETED calendar years of the horizon with a
# rate (owner decision 15 December 2026: the partial reporting year is shown, never averaged; a custom range averages the
# whole calendar years inside it). Nothing is stored, saved, audited or written to a workbook. Every difference
# and change is computed from the rates as displayed (percent, two decimals, half-up), so the figures add up on the page.
# Explicit cases: a year without an opening balance has NO rate (never 0%) and is left out of the average, which
# then covers the years where both the bank and the SBA have a rate (stated); a year before 2006 (payoff dates incomplete
# in the FOIA data, U-6) is never displayed; the partial reporting year is its observed rate, never annualized.
# C-9 / U-2 (past-maturity payoffs) are not implemented: the rule set is the paid-in-full rate's.
HORIZON_YEARS = {"5y": 5, "10y": 10, "20y": 20}     # Last 5 / 10 / 20 years: that many calendar years
FY2000_FIRST_YEAR = 2000                            # FY2000 onward: calendar years from 2000 (before the 2006 floor)
FIRST_RELIABLE_YEAR = 2006                          # prepayment.PIF_DATES_RELIABLE_FROM
# Why 2006 (U-6; checked against the 30 September 2026 FOIA files, 15 December 2026): the data have no PaidInFullDate
# before May 2005 and every earlier payoff is dated in 2005, so earlier years show almost no payoffs on an opening balance
# that still holds those loans, and 2005 holds the payoffs of many earlier years at once.
RELIABLE_FROM_NOTE = (
    "Annual Implied CPR is shown from 2006, the first reliable year. The SBA FOIA data have no paid-in-full date before "
    "May 2005: loans paid off earlier are all dated in 2005. A year before 2005 would therefore show almost no payoffs "
    "against an opening balance that still includes loans already repaid, and 2005 would show the payoffs of many "
    "earlier years at once. 2006 is the first year whose payoffs and opening balance are both correctly dated.")
ANNUAL_TITLE = "Annual Implied CPR"
ANNUAL_DISCLOSURE = (
    "Annual Implied CPR is an estimated CPR proxy based on original loan amounts: the original amount of loans paid in "
    "full during the calendar year ÷ the estimated opening balance of that year (prior year-end roll-forward of "
    "original amounts: loans disbursed, less loans paid in full or charged off). The SBA FOIA data have no principal "
    "balances or scheduled principal payments, so it is not a conventional CPR.",
    "Population: the bank's full available loan history and, for the SBA benchmark, every eligible SBA 7(a) loan in the "
    "bank's industries, with the selected loan segment and N/A option. The analysis horizon sets only the calendar years "
    "shown, not the loans, so a year's rate is the same under every horizon.",
    "It uses the same approved formula as the paid-in-full rate shown below (the two are equal under Full history) and "
    "the same rules: every payoff counts, including payoffs at or after maturity; a loan disbursed and paid off in the "
    "same year counts in that year's payoffs but in no opening balance; a loan with no recorded payoff or charge-off "
    "stays in the balance. Years are calendar years of the payoff, whatever the loan's origination year.",
    "Average Implied CPR = 1 − [product of (1 − Annual Implied CPR)]^(1/N) over the N completed calendar years of the "
    "selected horizon that have a rate for both the bank and the SBA benchmark: the constant annual rate that, applied "
    "every year, gives the same overall payoff as the years' rates in turn. The partial reporting year is shown on the "
    "graph as observed but is not part of the average (it is never annualized). A custom range shows and averages only "
    "the whole calendar years inside it (and the partial year only when its whole observed period is inside): a year "
    "only partly inside the range is not shown, since its rate includes activity outside the selected dates.")
MINUS = "\u2212"
MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December")


def _shown(rate):
    """A rate as the displayed percentage (two decimals, half-up) as a Decimal; None stays None."""
    from decimal import ROUND_HALF_UP, Decimal
    if rate is None or isinstance(rate, bool) or not isinstance(rate, (int, float)) or not math.isfinite(rate):
        return None                    # hotfix 15 December 2026: never a crash on a non-finite or complex value
    return (Decimal(repr(rate)) * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _exact_pc(rate):
    """A rate for an explanation: two decimals, or four when two would hide that it is not exactly 100%."""
    d = _shown(rate)
    return f"{rate * 100:.4f}%" if d == 100 and rate != 1 else _pc(d)


def _side(key):
    return "the bank" if key == "bank" else "the SBA benchmark"


OVER_100_NOTE = ("An annual rate can exceed 100% when loans disbursed and repaid within the same year count in that "
                 "year's payoffs but not in its estimated opening balance (which holds only loans outstanding at the "
                 "start of the year).")


def _pc(d):
    return f"{d:.2f}%"


def _pts(d):
    a = abs(d)
    return f"{a:.2f} percentage point" + ("" if a == 1 else "s")


def _change(who, now, before, prev_year):
    if now == before:
        return f"{who} was unchanged at {_pc(now)}"
    return f"{who} {'rose' if now > before else 'fell'} by {_pts(now - before)} (from {_pc(before)} in {prev_year})"


def display_range(horizon, first, last, partial, as_of=None):
    """Calendar years the analysis horizon asks for, before the FIRST_RELIABLE_YEAR floor: (want_first, want_last,
    avg_first, avg_last). want_*: the years on the graph; avg_*: the completed years averaged (rule C-11, owner decision
    15 December 2026). first / last: the section's first and last years; partial: whether `last` is a partial reporting
    year (never averaged; the last completed year is then last - 1); as_of: its observation date.
    Last 5 / 10 / 20 years: the N completed calendar years ending with the last completed year, and the partial year on
    the graph. FY2000 onward: 2000 onward. Full history (or no horizon): every year. A custom range (owner decision 15
    December 2026): only the whole calendar years inside it (1 January to 31 December both inside), and the partial
    reporting year only when its whole observed period (1 January to the AsOfDate) is inside; a year only partly inside
    the range is never shown, since its rate includes activity outside the selected dates. With no such year,
    want_first > want_last (the card then explains)."""
    from datetime import date
    h = horizon or {}
    kind = h.get("kind")
    done = last - 1 if partial else last                                # last completed calendar year
    if kind in HORIZON_YEARS:
        return done - HORIZON_YEARS[kind] + 1, last, done - HORIZON_YEARS[kind] + 1, done
    if kind == "fy2000":
        return FY2000_FIRST_YEAR, last, FY2000_FIRST_YEAR, done
    if kind == "custom" and h.get("start") and h.get("end"):
        s, e = date.fromisoformat(str(h["start"])[:10]), date.fromisoformat(str(h["end"])[:10])
        a0 = s.year if (s.month, s.day) == (1, 1) else s.year + 1
        a1 = min(e.year if (e.month, e.day) == (12, 31) else e.year - 1, done)
        whole_partial = bool(partial and as_of and s <= date(last, 1, 1) and e >= as_of)
        if a0 > a1:                                                     # no whole completed year inside the range
            return (last, last, a0, a1) if whole_partial else (a0, a1, a0, a1)
        return a0, (last if whole_partial else a1), a0, a1
    return first, last, first, done

def annual(pp, horizon=None, empty=False):
    """The Annual Implied CPR display block of a prepayment section (the graph's fixed population), or None (no
    section, or none available). horizon: the analysis horizon, which selects the calendar years displayed only."""
    if empty or not pp or not pp.get("available") or not (pp.get("lender") or {}).get("rows"):
        return None
    rows = pp["lender"]["rows"]
    bench = pp.get("benchmark")
    brow = {r["year"]: r for r in bench["rows"]} if bench else {}
    lrow = {r["year"]: r for r in rows}
    as_of = _as_date(pp.get("as_of"))
    last = rows[-1]["year"]
    want_first, want_last, avg_first, avg_last = display_range(horizon, rows[0]["year"], last,
                                                               bool(rows[-1].get("partial")), as_of)
    shown = [r for r in rows if max(want_first, FIRST_RELIABLE_YEAR) <= r["year"] <= want_last]
    if not shown:
        if want_first <= want_last < FIRST_RELIABLE_YEAR:
            span = str(want_first) if want_first == want_last else f"{want_first}–{want_last}"
            return {"title": ANNUAL_TITLE, "unavailable": f"The selected horizon covers {span}, "
                    f"before {FIRST_RELIABLE_YEAR}. " + RELIABLE_FROM_NOTE}
        h = horizon or {}
        if h.get("kind") == "custom":
            return {"title": ANNUAL_TITLE, "unavailable": (
                f"The selected range ({h.get('start')} to {h.get('end')}) contains no whole calendar year from "
                f"{FIRST_RELIABLE_YEAR} onward" + (f", nor the whole observed period of {last} (January 1 to "
                f"{as_of:%B} {as_of.day})" if rows[-1].get("partial") and as_of else "") + ", so no Annual Implied "
                "CPR is shown: the rates are calendar-year rates, and a year only partly inside the range would "
                "include activity outside the selected dates.")}
        return None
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
            sent.append(f"In {span}, the bank had no estimated opening balance (no loans outstanding at the start of "
                        "the year), so it has no rate: this is not a 0% rate." + (f" The industry-matched SBA benchmark's Annual Implied CPR was {_pc(s)}."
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
            tip.append("Not in the Average Implied CPR (partial year)")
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
                      "pif_dates_caveat": bool(r.get("pif_dates_caveat")), "tooltip": tip, "sentences": sent,
                      "in_average": not part and max(avg_first, FIRST_RELIABLE_YEAR) <= y <= avg_last})
    notes = list(ANNUAL_DISCLOSURE)
    pt = [x for x in years if x["partial"]]
    if pt:
        x = pt[-1]
        notes.append(f"{x['label']}: a partial reporting year ({x['months']} months, through {as_of:%B} {as_of.day}, "
                     f"{x['year']}), shown as observed and not annualized; it is not comparable with full years.")
    if not bench:
        notes.append("SBA benchmark: " + (pp.get("benchmark_note") or "not available for this selection."))
    if want_first < FIRST_RELIABLE_YEAR:
        notes.append(f"Years before {FIRST_RELIABLE_YEAR} are not shown, so the years shown and the Average Implied "
                     f"CPR start in {years[0]['year']}. " + RELIABLE_FROM_NOTE)
    full = [x["year"] for x in years if not x["partial"]]
    return {"title": ANNUAL_TITLE, "years": years, "first": years[0]["year"], "last": years[-1]["year"],
            "n_years": len(years), "requested": [want_first, want_last], "horizon_kind": (horizon or {}).get("kind"),
            "default_year": full[-1] if full else years[-1]["year"],
            "benchmark": bool(bench), "notes": notes,
            "average": average(years, bool(bench), as_of, avg_last - avg_first + 1
                               if (horizon or {}).get("kind") in (*HORIZON_YEARS, "custom") else None),
            "source": "Paid-in-full rate (prepayment.rates) of the lender's full available history under the analysis "
                      "criteria, and of its industry-matched SBA benchmark"}


def average(years, bench, as_of, wanted=None):
    """Average Implied CPR (rule C-11, client requirement 15 December 2026) = 1 - [product(1 - annual rate)]^(1/N): the
    geometric average annual rate over the completed calendar years first..last shown (in_average) that have a rate for
    the bank and, when there is a benchmark, for the SBA too, so both figures cover the same N years. Full precision;
    only the displayed figure is rounded. Years without a rate are left out and named (never counted as 0%); the partial
    reporting year is never averaged (C-7: not annualized). wanted: the number of completed years the horizon asks for
    (Last 5 / 10 / 20 years, a custom range), to state a shorter average."""
    pool = [x for x in years if x["in_average"]]
    use = [x for x in pool if x["bank"] is not None and (not bench or x["sba"] is not None)]
    missing = [x for x in pool if x not in use]
    part = [x for x in years if x["partial"]]
    part_note = (f"{part[-1]['label']} is shown as observed ({part[-1]['months']} months through {as_of:%B} "
                 f"{as_of.day}, {part[-1]['year']}) but is not part of the average: a partial year is never "
                 "annualized.") if part else None
    if not use:
        reason = ("The selected range does not contain a whole completed calendar year (1 January to 31 December) "
                  "from 2006 onward, so no average is available." if not pool else "No completed year shown has a rate for " +
                  ("both the bank and the SBA benchmark." if bench else "the bank."))
        return {"available": False, "reason": reason, "notes": [part_note] if part_note else []}
    keys = ("bank", "sba") if bench else ("bank",)
    # Hotfix 15 December 2026: a rate above 100% makes (1 - rate) negative, so the geometric average is undefined (a
    # negative product has no real N-th root). The rates are kept and shown; only the average is not given.
    over = [(x, k) for x in use for k in keys if x[k] > 1]
    if over:
        named = "; ".join(f"{x['label']}: {_side(k)} {_exact_pc(x[k])}" for x, k in over)
        return {"available": False, "over_100": [{"year": x["year"], "side": k, "rate": x[k]} for x, k in over],
                "reason": "Average not available: the Average Implied CPR is undefined when an annual rate in the "
                          f"period exceeds 100% ({named}). The annual rates are shown as calculated.",
                "notes": [OVER_100_NOTE] + ([part_note] if part_note else [])}
    n = len(use)
    geo = lambda key: 1.0 - math.prod(1.0 - x[key] for x in use) ** (1.0 / n)  # noqa: E731
    b = geo("bank")
    s = geo("sba") if bench else None
    bs, ss = _shown(b), _shown(s)
    diff = bs - ss if ss is not None else None
    period = use[0]["label"] if n == 1 else f"{use[0]['label']} to {use[-1]['label']}"
    yrs = f"{n} completed year{'s' if n != 1 else ''}"
    text = (f"Average Implied CPR, {period} ({yrs}): {_pc(bs)} a year for the bank" +
            (f", compared with {_pc(ss)} for the industry-matched SBA benchmark ("
             + ("the same)." if diff == 0 else f"{_pts(diff)} {'higher' if diff > 0 else 'lower'}).")
             if ss is not None else "."))
    notes = [part_note] if part_note else []
    full = [(x, k) for x in use for k in keys if x[k] == 1]
    if full:
        notes.append("An annual rate of exactly 100% (" + "; ".join(f"{x['label']}: {_side(k)}" for x, k in full) +
                     ") means the year's whole estimated opening balance was paid off; it is included, and it makes "
                     "that side's average 100.00%.")
    if missing:
        notes.append("Not included (no rate" + (" for the bank or the SBA benchmark" if bench else "") + "): "
                     + ", ".join(x["label"] for x in missing) + f". The average is over the other {n}.")
    if wanted and n < wanted and not missing:
        notes.append(f"Average of {yrs} ({period}), not {wanted}: the completed years with a rate in the selected "
                     "horizon.")
    return {"available": True, "period": period, "n": n, "first": use[0]["year"], "last": use[-1]["year"],
            "years": [x["year"] for x in use], "missing_years": [x["year"] for x in missing],
            "bank": b, "sba": s, "bank_text": _pc(bs), "sba_text": _pc(ss) if ss is not None else "not available",
            "diff_pp": float(diff) if diff is not None else None, "text": text, "notes": notes,
            "formula": "1 − [product of (1 − Annual Implied CPR)]^(1/N)"}

def compare_rows(columns, top, as_of=None):
    """Compare Lenders: implied CPR of each lender's displayed pooled prepayment curve (column "_loan_age"), rows =
    age 0..top-1, one cell per lender (None = age not reached)."""
    per = [bank_pooled(c.get("_loan_age"), as_of) for c in columns]
    return [{"age": k, "cells": [p[k] if p and k < len(p) else None for p in per]} for k in range(top)]
