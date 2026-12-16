"""Implied CPR: the Annual Implied CPR card (Portfolio Analysis, Prepayments) and the R-17 pooled loan-age rows of
Compare Lenders.

Display only: derived at display time from figures the payload already holds; nothing is stored, saved, audited or
written to a workbook (a saved analysis records only the user's N for the Average Implied CPR, rule C-13).

R-17 (client request 2026-12-08): Implied CPR(k) = 1 - (1 - s(k)) ^ (1 / k), s(k) = the approved pooled loan-age curve
point (loan_age.pooled_curves via loan_age.panel) exactly as displayed, with its own settings. Since the Static Pool
simplification (client request 16 December 2026) it is shown only in Compare Lenders; the per-vintage dashboard card
("Implied CPR by loan age") was removed with the other Static Pool cards above the Workbook tables.

Explicit cases (a reason instead of a value, never a silent blank):
  k = 0                                   -> "no seasoning (age 0)"
  V + k = the AsOfDate's year, AsOfDate not 31 December -> "partial year — not annualized" (existing rule)
  original amount 0 / share missing       -> "no originations"
  share < 0 or > 1 (or not a number)      -> "invalid share"
  pooled curve point suppressed           -> "not shown: fewer than N contributing vintages" (approved display rule)
  share = 1                               -> 100%.
"""
import math
from datetime import date

from . import prepayment as PP

REASONS = {"no_seasoning": "no seasoning (age 0)",
           "partial_year": "partial year — not annualized",
           "no_originations": "no originations",
           "invalid_share": "invalid share",
           "suppressed": "not shown: fewer than {n} contributing vintages"}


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


def display_payload(payload, cpr_n=None):
    """A shallow copy of the payload with "annual_cpr" (annual()) for display; the given payload is not changed. Apply
    after every other display transform (NAICS display copy). The Annual Implied CPR chart was approved on 14 December
    2026 with the approved-methodology switch: with the kill switch (FBX_APPROVED_METHODOLOGY other than "1") the
    payload is returned unchanged.
    The graph's population is the payload's own prepayment section, the loans of the analysis horizon shown in the
    paid-in-full rate chart (rule C-12, client decision 15 December 2026). cpr_n: the N requested for the Average
    Implied CPR (rule C-13; a link or saved-analysis value, validated by annual()); None or "" = the default."""
    from . import methodology as M
    if not M.approved():
        return payload
    hz = (payload.get("criteria") or {}).get("horizon") or {}
    pop = payload.get("prepayment")
    a = annual(pop, hz, empty=payload.get("empty"), n=cpr_n) if pop is not None else None
    return dict(payload, annual_cpr=a) if a is not None else payload


# ---------------------------------------------------------------- Annual Implied CPR (client approval 2026-12-14)
# The rate IS the approved annual paid-in-full rate (prepayment.rates(): original amount of loans paid in full in the
# calendar year / estimated opening balance, rules C-1 to C-3, C-7), bank and industry-matched SBA benchmark, of the
# page's own prepayment section (rule C-12, client decision 15 December 2026, replacing the full-history population of
# C-10): the loans of the analysis horizon under its segment / threshold / N/A criteria, exactly the rates of the
# paid-in-full rate chart. The horizon also selects the calendar years displayed. Average Implied CPR (client requirement 15 December 2026, rule C-11; replaces the Cumulative Implied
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
FIRST_RELIABLE_YEAR = PP.PIF_DATES_RELIABLE_FROM    # 2006: one definition (ENGINEERING_PRINCIPLES.md H-1)
# Rule C-13 (client request 16 December 2026): the user chooses N, the number of most recent completed calendar years
# of the analysis horizon that the Average Implied CPR averages. N_MIN is governed; the maximum is dataset-derived:
# the completed calendar years the horizon displays from FIRST_RELIABLE_YEAR onward (the years marked in_average:
# never the partial reporting year, never a year before the floor, never a year outside the selected range or the
# release's data). Nothing here depends on the current date or a fixed year: a later release adds its completed years.
# Default: the maximum (owner decision 16 December 2026), which is exactly the average shown before C-13.
N_MIN = 2


def parse_n(raw, n_max):
    """(N, message) for a requested N: raw None / "" = the default (n_max), no message. Anything else must be a whole
    number from N_MIN to n_max; otherwise the default is used and the message says why (shown on the card)."""
    if raw is None or str(raw).strip() == "":
        return n_max, None
    txt = str(raw).strip()[:12]
    n = int(txt) if txt.isascii() and txt.isdigit() else None
    if n is None or not N_MIN <= n <= n_max:
        return n_max, (f"N = {txt} is not valid for this horizon: N must be a whole number from {N_MIN} to {n_max} "
                       f"(the completed calendar years from {FIRST_RELIABLE_YEAR} in the selected period). The maximum, "
                       f"N = {n_max}, is shown.")
    return n, None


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
    "Population: the same loans as the paid-in-full rate chart below: the bank's loans first disbursed within the "
    "analysis horizon and, for the SBA benchmark, the eligible SBA 7(a) loans in the bank's industries in the same "
    "horizon, with the selected loan segment and N/A option. Under a shorter horizon only recent loans count, so early "
    "years can show low rates or no rate (no opening balance).",
    "It is the paid-in-full rate shown below, year for year, with the same rules: every payoff counts, including "
    "payoffs at or after maturity; a loan disbursed and paid off in the same year counts in that year's payoffs but in "
    "no opening balance; a loan with no recorded payoff or charge-off stays in the balance. Years are calendar years of "
    "the payoff, whatever the loan's origination year.",
    "Average Implied CPR = 1 − [product of (1 − Annual Implied CPR)]^(1/N) over the N completed calendar years of the "
    "selected horizon that have a rate for both the bank and the SBA benchmark: the constant annual rate that, applied "
    "every year, gives the same overall payoff as the years' rates in turn. The partial reporting year is shown on the "
    "graph as observed but is not part of the average (it is never annualized). A custom range shows and averages only "
    "the whole calendar years inside it (and the partial year only when its whole observed period is inside): a year "
    "only partly inside the range is not shown, since its rate includes activity outside the selected dates.")
SBA_TITLE = "SBA benchmark Annual Implied CPR by industry"
SBA_ALL = "All Industries"
SBA_DISCLOSURE = (
    ANNUAL_DISCLOSURE[0],
    "Population: the eligible SBA 7(a) loans in the selected industry (All Industries: the lender's industries combined, "
    "one population, not an average of industry rates; the same loans as the SBA benchmark above) that meet the "
    "page's criteria: loan origination period, loan segment and threshold, and N/A option. The calendar years are "
    "this population's own; the lender's loans are not shown here.",
    ANNUAL_DISCLOSURE[2],
    "Average Implied CPR = 1 − [product of (1 − Annual Implied CPR)]^(1/N) over the N most recent completed calendar "
    "years of the selected period that have a rate; a year without a rate is named and left out. The partial reporting "
    "year is shown as observed but never averaged. N is chosen here independently of the lender comparison above.")


def sba_view(sec, horizon=None, n=None, industry=None):
    """The SBA-only industry section's display block (client request 16 December 2026) from prepayment.sba_population
    (sec; None = no SBA benchmark for this selection): the same annual() and average() as the lender comparison, on
    the SBA population's own rows, with its own N (rule C-13; every N's average is included, so N changes on the page
    without a request). industry None = All Industries."""
    name = industry if industry is not None else SBA_ALL
    base = {"title": SBA_TITLE, "industry": industry, "industry_label": name}
    if sec is None:
        return dict(base, unavailable="The SBA benchmark for this selection is shown for Full history only, as the "
                                      "prepayment benchmark above.")
    if not sec.get("available"):
        return dict(base, unavailable=sec["reason"])
    pp = {"available": True, "as_of": sec["as_of"], "lender": {"rows": sec["rows"]}, "benchmark": None}
    a = annual(pp, horizon, n=n, subj=subject("the selected SBA population", "the selected SBA population's",
                                               SBA_DISCLOSURE))
    return dict(base, loans=sec["loans"], orig=sec["orig"], date_exceptions=sec["date_exceptions"], rows=sec["rows"],
                annual=a if a is not None else {"title": ANNUAL_TITLE, "unavailable": "No calendar year of this "
                                                "population falls in the selected period."})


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


BANK = {"who": "the bank", "whose": "the bank's", "single": False, "notes": None}


def subject(who, whose, notes):
    """The wording of a single-series card (the SBA-only industry section, client request 16 December 2026): the series
    is carried under the "bank" keys with no comparison side; who / whose name it in every sentence; notes replace the
    lender-vs-SBA disclosure. The calculation is the same."""
    return {"who": who, "whose": whose, "single": True, "notes": list(notes)}


def _side(key, subj=None):
    return (subj or BANK)["who"] if key == "bank" else "the SBA benchmark"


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

def annual(pp, horizon=None, empty=False, n=None, subj=None):
    """The Annual Implied CPR display block of a prepayment section (the graph's fixed population), or None (no
    section, or none available). horizon: the analysis horizon, which selects the calendar years displayed only.
    n: the requested N of the Average Implied CPR (rule C-13; parse_n). The block carries the average for EVERY valid
    N ("averages"), computed here from the same annual rates, so the page changes N without a request; "average" is
    the selected N's."""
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
    S = subj or BANK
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
            sent.append(f"In {span}, {S['who']} had no estimated opening balance (no loans outstanding at the start of "
                        "the year), so it has no rate: this is not a 0% rate." + (f" The industry-matched SBA benchmark's Annual Implied CPR was {_pc(s)}."
                                       if s is not None else ""))
        elif s is None and S["single"]:
            sent.append(f"In {span}, {S['whose']} Annual Implied CPR was {_pc(b)}.")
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
                parts = ([_change(f"{S['whose']} rate", b, pb, prev)] if cb is not None else []) + \
                        ([_change("the SBA benchmark's", s, ps, prev)] if cs is not None else [])
                if parts:
                    sent.append(f"Compared with {prev}, " + " and ".join(parts) + ".")
                if b is not None and pb is None:
                    sent.append(f"No comparison with {prev}: {S['who']} has no figure for that year.")
                fmt = lambda c: "–" if c is None else ("no change" if c == 0 else  # noqa: E731
                                                            f"{'+' if c > 0 else MINUS}{abs(c):.2f} pts")
                tip.append(f"Change from {prev}: bank {fmt(cb)}" + (f", SBA {fmt(cs)}" if bench else ""))
            else:
                sent.append(f"No comparison with {y - 1}: {S['who']} has no figure for that year.")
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
    notes = list(S["notes"] if S["notes"] is not None else ANNUAL_DISCLOSURE)
    pt = [x for x in years if x["partial"]]
    if pt:
        x = pt[-1]
        notes.append(f"{x['label']}: a partial reporting year ({x['months']} months, through {as_of:%B} {as_of.day}, "
                     f"{x['year']}), shown as observed and not annualized; it is not comparable with full years.")
    if not bench and not S["single"]:
        notes.append("SBA benchmark: " + (pp.get("benchmark_note") or "not available for this selection."))
    if want_first < FIRST_RELIABLE_YEAR:
        notes.append(f"Years before {FIRST_RELIABLE_YEAR} are not shown, so the years shown and the Average Implied "
                     f"CPR start in {years[0]['year']}. " + RELIABLE_FROM_NOTE)
    full = [x["year"] for x in years if not x["partial"]]
    wanted = avg_last - avg_first + 1 if (horizon or {}).get("kind") in (*HORIZON_YEARS, "custom") else None
    n_max = sum(1 for x in years if x["in_average"])          # dataset-derived maximum N (rule C-13)
    if n_max >= N_MIN:
        n_sel, n_msg = parse_n(n, n_max)
        averages = {str(k): average(years, bool(bench), as_of, wanted if k == n_max else None, k, subj)
                    for k in range(N_MIN, n_max + 1)}
        n_input = {"min": N_MIN, "max": n_max, "default": n_max, "selected": n_sel, "message": n_msg,
                   "floor": FIRST_RELIABLE_YEAR}
        avg = averages[str(n_sel)]
    else:   # fewer than N_MIN completed years: no N to choose (not decided by the client; the pre-C-13 average stands)
        averages, n_input, avg = None, None, average(years, bool(bench), as_of, wanted, subj=subj)
    return {"title": ANNUAL_TITLE, "years": years, "first": years[0]["year"], "last": years[-1]["year"],
            "n_years": len(years), "requested": [want_first, want_last], "horizon_kind": (horizon or {}).get("kind"),
            "default_year": full[-1] if full else years[-1]["year"],
            "benchmark": bool(bench), "notes": notes,
            "average": avg, "averages": averages, "n_input": n_input,
            "source": "Paid-in-full rate (prepayment.rates) of the analysis's prepayment section: the lender's loans in "
                      "the analysis horizon under its criteria, and its industry-matched SBA benchmark"}


def average(years, bench, as_of, wanted=None, n=None, subj=None):
    """Average Implied CPR (rule C-11, client requirement 15 December 2026) = 1 - [product(1 - annual rate)]^(1/N): the
    geometric average annual rate over the completed calendar years first..last shown (in_average) that have a rate for
    the bank and, when there is a benchmark, for the SBA too, so both figures cover the same N years. Full precision;
    only the displayed figure is rounded. Years without a rate are left out and named (never counted as 0%); the partial
    reporting year is never averaged (C-7: not annualized). wanted: the number of completed years the horizon asks for
    (Last 5 / 10 / 20 years, a custom range), to state a shorter average.
    n (rule C-13): only the n most recent of those completed years (the selected averaging period); a year in it
    without a rate is left out and named as before, so the years averaged can be fewer than n (both are stated). Every
    safeguard (no rate, partial year, a rate above 100%, exactly 100%) applies to the selected years. None = all."""
    S = subj or BANK
    pool = [x for x in years if x["in_average"]]
    if n is not None:
        pool = pool[-n:]
    win = {"n_selected": len(pool), "window": [pool[0]["year"], pool[-1]["year"]] if pool else None,
           "window_period": (pool[0]["label"] if len(pool) == 1 else f"{pool[0]['label']} to {pool[-1]['label']}")
           if pool else None}
    use = [x for x in pool if x["bank"] is not None and (not bench or x["sba"] is not None)]
    missing = [x for x in pool if x not in use]
    part = [x for x in years if x["partial"]]
    part_note = (f"{part[-1]['label']} is shown as observed ({part[-1]['months']} months through {as_of:%B} "
                 f"{as_of.day}, {part[-1]['year']}) but is not part of the average: a partial year is never "
                 "annualized.") if part else None
    if not use:
        reason = ("The selected range does not contain a whole completed calendar year (1 January to 31 December) "
                  "from 2006 onward, so no average is available." if not pool else "No completed year shown has a rate for " +
                  ("both the bank and the SBA benchmark." if bench else f"{S['who']}."))
        return {"available": False, "reason": reason, "notes": [part_note] if part_note else [], **win}
    keys = ("bank", "sba") if bench else ("bank",)
    # Hotfix 15 December 2026: a rate above 100% makes (1 - rate) negative, so the geometric average is undefined (a
    # negative product has no real N-th root). The rates are kept and shown; only the average is not given.
    over = [(x, k) for x in use for k in keys if x[k] > 1]
    if over:
        named = "; ".join(f"{x['label']}: {_side(k, S)} {_exact_pc(x[k])}" for x, k in over)
        return {"available": False, "over_100": [{"year": x["year"], "side": k, "rate": x[k]} for x, k in over],
                "reason": "Average not available: the Average Implied CPR is undefined when an annual rate in the "
                          f"period exceeds 100% ({named}). The annual rates are shown as calculated.",
                "notes": [OVER_100_NOTE] + ([part_note] if part_note else []), **win}
    n = len(use)
    geo = lambda key: 1.0 - math.prod(1.0 - x[key] for x in use) ** (1.0 / n)  # noqa: E731
    b = geo("bank")
    s = geo("sba") if bench else None
    bs, ss = _shown(b), _shown(s)
    diff = bs - ss if ss is not None else None
    period = use[0]["label"] if n == 1 else f"{use[0]['label']} to {use[-1]['label']}"
    yrs = f"{n} completed year{'s' if n != 1 else ''}"
    text = (f"Average Implied CPR, {period} ({yrs}): {_pc(bs)} a year for {S['who']}" +
            (f", compared with {_pc(ss)} for the industry-matched SBA benchmark ("
             + ("the same)." if diff == 0 else f"{_pts(diff)} {'higher' if diff > 0 else 'lower'}).")
             if ss is not None else "."))
    notes = [part_note] if part_note else []
    full = [(x, k) for x in use for k in keys if x[k] == 1]
    if full:
        notes.append("An annual rate of exactly 100% (" + "; ".join(f"{x['label']}: {_side(k, S)}" for x, k in full) +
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
            "formula": "1 − [product of (1 − Annual Implied CPR)]^(1/N)", **win}

def compare_rows(columns, top, as_of=None):
    """Compare Lenders: implied CPR of each lender's displayed pooled prepayment curve (column "_loan_age"), rows =
    age 0..top-1, one cell per lender (None = age not reached)."""
    per = [bank_pooled(c.get("_loan_age"), as_of) for c in columns]
    return [{"age": k, "cells": [p[k] if p and k < len(p) else None for p in per]} for k in range(top)]
