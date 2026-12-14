"""Analysis horizon (Step 4): one central approval-date cohort filter for the lender and the SBA benchmark.

Approved methodology (D1-D7, Horizon Analysis assessment revision 2):
  * the horizon selects loans by ApprovalDate, start and end inclusive (D1);
  * performance is observed through the release AsOfDate whatever the end date (D3) - the horizon never truncates
    statuses, charge-offs or payoffs, and the FOIA snapshot is never presented as a historical portfolio snapshot;
  * industry matching uses the lender's loans within the horizon (D4); bank and benchmark use the same approval
    window, intersected with the benchmark's FY2000-onward population (D5);
  * relative choices resolve from the release AsOfDate, not the system date;
  * Full history applies NO filter, so it reproduces the results without a horizon exactly.
Published records, dates, data-quality classifications and Date exceptions are untouched: the horizon only decides
which eligible loans form the cohort.

Approved edge-case rules (RULES): H1 missing / unreadable ApprovalDate -> excluded from date-filtered horizons and
disclosed; H2 the FY2000-onward preset follows D4 like every horizon.
"""
from datetime import date, timedelta

import config as C
from source_data import parse_date

KINDS = ("full", "5y", "10y", "20y", "fy2000", "custom")
LABELS = {"full": "Full available history", "5y": "Last 5 years", "10y": "Last 10 years", "20y": "Last 20 years",
          "fy2000": "FY2000 onward", "custom": "Custom date range"}
FY2000_START = date(1999, 10, 1)
METHODOLOGY = ("hz-1.0 (ApprovalDate cohort, start and end inclusive; performance observed through the AsOfDate; "
               "industry matching within the horizon; benchmark on the same approval window intersected with FY2000 "
               "onward; Full history = no filter)")
RULES = {
    "missing_approval_date": "Approved H1: a loan with a missing or unreadable ApprovalDate is excluded from every "
                             "date-filtered horizon (lender and SBA benchmark alike) and disclosed by count and original "
                             "amount; it stays in Full history with its published values and classifications.",
    "fy2000_industries": "Approved H2 (D4): the SBA benchmark uses the lender's industries among its loans approved in "
                         "the selected horizon. The existing FY2000 comparison of a Full-history analysis uses the "
                         "industries of ALL the lender's loans, so its benchmark can also include SBA loans in industries "
                         "where the lender lent only before FY2000; the two benchmark populations can therefore differ.",
}


RULES_CONSOLIDATED = {   # §9.12: the same rules under the consolidated criteria (FirstDisbursementDate basis)
    "missing_approval_date": "H1 under the consolidated criteria: the window is on FirstDisbursementDate, which every "
                             "eligible loan has (eligibility requires it), so no loan is excluded for a missing date; a "
                             "missing ApprovalDate does not affect the selection.",
    "fy2000_industries": "H2 (D4): the SBA benchmark uses the lender's industries among its loans selected by the "
                         "analysis criteria (first disbursed in the horizon, loan segment, N/A option); SBA loans are "
                         "selected by the same criteria.",
}


def rule(name, h):
    return (RULES_CONSOLIDATED if is_consolidated(h) else RULES)[name]


class HorizonError(ValueError):
    """An invalid or unsupported horizon selection: reported to the user, never silently replaced (6A)."""


def _years_back(as_of, n):
    try:
        d = as_of.replace(year=as_of.year - n)
    except ValueError:                                                  # 29 February -> 28 February
        d = as_of.replace(year=as_of.year - n, day=28)
    return d + timedelta(days=1)


def _iso(text, what):
    t = (text or "").strip()
    if not t:
        raise HorizonError(f"Enter both a start and an end date in the form YYYY-MM-DD ({what} is missing).")
    try:
        if len(t) != 10:
            raise ValueError
        return date.fromisoformat(t)
    except ValueError:
        raise HorizonError(f"The {what} '{t}' is not a valid date in the form YYYY-MM-DD.") from None


def resolve(kind, as_of, start=None, end=None, earliest=None):
    """{kind, label, start, end, as_of, filter} for a selection. start / end are ISO strings for 'custom' only.
    `earliest` = earliest ApprovalDate of the release's eligible loans (shown for Full history; never a filter)."""
    kind = (kind or "full").strip()
    if kind not in KINDS:
        raise HorizonError(f"Unknown analysis horizon '{kind}'. Choose one of: " + ", ".join(LABELS.values()) + ".")
    if kind != "custom" and (start or end):
        raise HorizonError("Start and end dates apply only to a custom range.")
    if kind == "full":
        s, e = earliest, as_of
    elif kind == "fy2000":
        s, e = FY2000_START, as_of
    elif kind == "custom":
        s, e = _iso(start, "start date"), _iso(end, "end date")
        if s > e:
            raise HorizonError(f"The start date ({s}) is after the end date ({e}).")
        if e > as_of:
            raise HorizonError(f"The SBA FOIA data are as of {as_of}; the end date ({e}) cannot be later.")
    else:
        n = int(kind[:-1])
        s, e = _years_back(as_of, n), as_of
    label = (f"{LABELS[kind]}: loans approved {s or 'since the first record'} to {e}; performance observed through {as_of}")
    return {"kind": kind, "label": LABELS[kind], "start": s.isoformat() if s else None, "end": e.isoformat(),
            "as_of": as_of.isoformat(), "observation_date": as_of.isoformat(), "filter": kind != "full",
            "description": label}


def approval_date(row):
    t = (row.get("ApprovalDate") or "").strip()
    if not t:
        return None
    try:
        return parse_date(t)
    except (ValueError, TypeError, IndexError):
        return None


def select(rows, h):
    """The horizon cohort of the eligible rows (Full history: every row, unchanged)."""
    return select_disclosed(rows, h)[0]


def select_disclosed(rows, h):
    """(cohort, excluded) for a horizon. Approved H1: under a date-filtered horizon a loan with a missing or unreadable
    ApprovalDate cannot be placed and is EXCLUDED from the cohort - never inferred or corrected - and disclosed as
    excluded = {"loans", "orig"}. Full history keeps every record (excluded = 0).
    Consolidated criteria (h["basis"] == "disbursement", client approval 2026-12-14): the cohort is the loans meeting
    every criterion (criteria_ok); excluded = 0 (every eligible loan has a FirstDisbursementDate)."""
    none = {"loans": 0, "orig": 0.0}
    if is_consolidated(h):
        return [r for r in rows if criteria_ok(r, h)], none
    if not h["filter"]:
        return list(rows), none
    s, e = date.fromisoformat(h["start"]), date.fromisoformat(h["end"])
    out, bad = [], dict(none)
    for r in rows:
        d = approval_date(r)
        if d is None:
            bad["loans"] += 1
            bad["orig"] += float((r.get("GrossApproval") or "0").strip() or 0)
            continue
        if s <= d <= e:
            out.append(r)
    return out, bad


def ordinal_window(h):
    """(first, last) approval-date ordinals of a filtering horizon, or None for Full history."""
    if not h["filter"]:
        return None
    return date.fromisoformat(h["start"]).toordinal(), date.fromisoformat(h["end"]).toordinal()


def key(h):
    k = (h["kind"], h["start"], h["end"]) if h["filter"] else ("full",)
    if is_consolidated(h):
        k += ("fd", h["segment"], h["threshold"], h["include_na"])
    return k


# ---------------------------------------------------------------- consolidated selection criteria (2026-12-14)
# Client approval recorded in MASTER_EXECUTION_PLAN §9.12: one set of criteria for every lender and SBA calculation.
#   date basis   the horizon window selects by FirstDisbursementDate (start and end inclusive), presets included;
#   FY2000 floor the benchmark population and the comparison ("FY2000 onward") blocks: FirstDisbursementDate on or
#                after FY2000_START (1 October 1999) instead of ApprovalFiscalYear >= 2000;
#   segment      "total", "above" (Standard: GrossApproval rounded to whole dollars > threshold, benchmark.above) or
#                "below" (Small: the rest); the threshold definition is unchanged;
#   include_na   False: loans whose NaicsDescription is blank or "N/A" are left out of lender and SBA populations.
# A horizon dict carries these as basis / segment / threshold / include_na; without basis it is the earlier
# (ApprovalDate) horizon, unchanged - saved analyses and the confirmed reproduction keep it.
SEGMENTS = ("total", "above", "below")
SEGMENT_LABELS = {"total": "Total", "above": "Standard", "below": "Small"}


def is_consolidated(h):
    return bool(h) and h.get("basis") == "disbursement"


def consolidate(h, threshold, segment="total", include_na=False):
    """The horizon h as consolidated criteria (a new dict; h is not changed)."""
    if segment not in SEGMENTS:
        raise HorizonError(f"Unknown loan segment '{segment}': choose total, above (Standard) or below (Small).")
    s = h["start"] if h["filter"] else None
    out = dict(h, basis="disbursement", segment=segment, threshold=int(threshold), include_na=bool(include_na))
    out["description"] = (f"{LABELS[h['kind']]}: loans first disbursed {s or 'since the first record'} to {h['end']}; "
                          f"performance observed through {h['as_of']}")
    return out


def disbursement_date(row):
    t = (row.get("FirstDisbursementDate") or "").strip()
    if not t:
        return None
    try:
        return parse_date(t)
    except (ValueError, TypeError, IndexError):
        return None


def is_na_industry(name):
    return name is None or not str(name).strip() or str(name).strip() == C.NA_SECTOR


def is_above(gross, threshold):
    """benchmark.above: GrossApproval rounded to whole dollars (Python round) greater than the threshold."""
    return round(gross or 0) > threshold


def _gross(row):
    t = (row.get("GrossApproval") or "").strip()
    return float(t) if t else 0.0


def verb(h):
    """Wording of the horizon's date basis (§9.12): 'first disbursed' under the consolidated criteria, else 'approved'."""
    return "first disbursed" if is_consolidated(h) else "approved"


def date_field(h):
    return "FirstDisbursementDate" if is_consolidated(h) else "ApprovalDate"


def criteria_ok(row, h):
    """A lender row meets the consolidated criteria h (window on FirstDisbursementDate, segment, N/A)."""
    if h["filter"]:
        d = disbursement_date(row)
        if d is None or not (h["start"] <= d.isoformat() <= h["end"]):
            return False
    seg = h["segment"]
    if seg != "total" and is_above(_gross(row), h["threshold"]) != (seg == "above"):
        return False
    if not h["include_na"] and is_na_industry(row.get("NaicsDescription")):
        return False
    return True


def in_floor(row, h=None):
    """The comparison ("FY2000 onward") population: consolidated criteria -> FirstDisbursementDate on or after
    1 October 1999; otherwise ApprovalFiscalYear >= 2000 (the earlier rule)."""
    if is_consolidated(h):
        d = disbursement_date(row)
        return d is not None and d >= FY2000_START
    v = (row.get("ApprovalFiscalYear") or "").strip()
    return bool(v) and float(v) >= C.BENCHMARK_FIRST_FY


FULL_KEY = ("full",)
assert C.BENCHMARK_FIRST_FY == 2000                                       # FY2000_START is the benchmark's first day
