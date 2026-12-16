"""Prepayment and liquidation analytics: the shared calculation engine for lenders and the SBA benchmark.

Client-confirmed methodology (2026-12-06; MASTER_EXECUTION_PLAN.md section 3). FalconBridge's data-room sheet
ChgOffs_byNAICs&ChgOffYr and the benchmark workbook use the same rules. For a population keyed by industry
(NaicsDescription) and calendar year Y:

  Orig(Y)     = sum GrossApproval, YEAR(FirstDisbursementDate) = Y          (FOIA!AO)
  PIForig(Y)  = sum GrossApproval, YEAR(PaidInFullDate) = Y, any status     (FOIA!AP)
  COorig(Y)   = sum GrossApproval, YEAR(ChargeOffDate) = Y, any status      (FOIA!AQ)
  COamt(Y)    = sum GrossChargeOffAmount, YEAR(ChargeOffDate) = Y
  Balance_end(Y) = Balance_end(Y-1) + Orig(Y) - COorig(Y) - PIForig(Y)
      (estimated: a running roll-forward of ORIGINAL amounts, no scheduled paydown)
  Opening(Y)     = Balance_end(Y-1)
  Paid-in-full rate(Y) = PIForig(Y) / Opening(Y)      (includes payoffs at or after maturity)
  Liquidation rate(Y)  = COorig(Y) / Opening(Y)       (original amount, not the charge-off amount)
  Loss severity(Y)     = COamt(Y) / COorig(Y)
  Cumulative prepayment (vintage V) = sum GrossApproval of V's loans with a PaidInFullDate / Orig(V)
  Partial year: shown as observed with the months covered; never annualized.

Existing validated rules, applied unchanged:
- Eligibility: source_data.exclusion_reason.
- F4 Date exceptions (date_controls): a year holds a loan only when its FirstDisbursementDate, and for a payoff or
  charge-off year the event date too, is on or before the AsOfDate. Other records are counted as date exceptions.
- Industry "N/A" is its own industry.

Notes (consequences of the rules, not extra rules):
- The roll-forward starts at the earliest year with any activity, so every origination whose payoff or charge-off is
  subtracted has also been added.
- A loan disbursed and paid off (or charged off) in the same year is in that year's numerator but in no opening
  balance.

Not implemented, pending client decisions (plan section 4): pooled multi-year rates (U-1), past-maturity payoff
inference (U-2), the $350,000 and term overlays (U-3, U-4).

One per-loan accumulator (_add) serves the lender rows and the release-wide streaming pass, so the two populations
differ only in their inputs. Pure functions, apart from the release grid's disk cache.
"""
import json
import os
import uuid
from datetime import date
from pathlib import Path

from . import generator_bridge as GB

C, S = GB.GC, GB.S
ENGINE_VERSION = "prepay-1.0"
GRID_CACHE_VERSION = 2     # 2: F-006 date-order exclusion
# The public FOIA data has no PaidInFullDate before 2005, and 2005 holds the earlier payoffs (static_pool.PIF_DATES_FROM).
# Years up to and including 2005 carry a caveat flag (open decision U-6); their figures are not altered.
PIF_DATES_RELIABLE_FROM = 2006
# Additive measures of a grid. Year-keyed, except pif_v (keyed by vintage).
YEAR_MEASURES = ("orig", "orig_n", "pif", "pif_n", "co", "co_n", "co_amt")
COUNTERS = ("loans", "dx_disbursed_after", "dx_disbursed_after_amt", "dx_pif_after", "dx_co_after",
            "pif_and_co", "pif_before_disbursement", "status_pif_without_date", "pif_date_status_not_pif",
            "chgoff_without_date")


def new_grid():
    g = {m: {} for m in YEAR_MEASURES}
    g["pif_v"] = {}
    g.update({k: 0 for k in COUNTERS})
    g["dx_disbursed_after_amt"] = 0.0
    return g


def _num(text):
    t = (text or "").strip().replace(",", "")
    return float(t) if t else 0.0


def _date(text):
    t = (text or "").strip()
    return S.parse_date(t) if t else None


def _bump(d, k, v):
    d[k] = d.get(k, 0) + v


def _add(g, as_of, fd, gross, pif, co, co_amt, status):
    """Add one eligible loan to grid g. fd: FirstDisbursementDate (date); pif / co: event dates or None."""
    g["loans"] += 1
    if pif is not None and co is not None:
        g["pif_and_co"] += 1
    if pif is not None and pif < fd:
        g["pif_before_disbursement"] += 1
    if status == "P I F" and pif is None:
        g["status_pif_without_date"] += 1
    if pif is not None and status != "P I F":
        g["pif_date_status_not_pif"] += 1
    if status == "CHGOFF" and co is None:
        g["chgoff_without_date"] += 1
    if fd > as_of:                                    # F4: disbursed after the AsOfDate -> Date exceptions row
        g["dx_disbursed_after"] += 1
        g["dx_disbursed_after_amt"] += gross
        return
    v = fd.year
    _bump(g["orig"], v, gross)
    _bump(g["orig_n"], v, 1)
    if pif is not None:
        if pif > as_of:                               # F4: event after the AsOfDate -> Date exceptions column
            g["dx_pif_after"] += 1
        else:
            _bump(g["pif"], pif.year, gross)
            _bump(g["pif_n"], pif.year, 1)
            _bump(g["pif_v"], v, gross)
    if co is not None:
        if co > as_of:
            g["dx_co_after"] += 1
        else:
            _bump(g["co"], co.year, gross)
            _bump(g["co_n"], co.year, 1)
            _bump(g["co_amt"], co.year, co_amt)


def grid(rows, as_of, key=None):
    """Grids of a lender's eligible rows (dicts keyed by FOIA field). key(row) -> group (default: one group "")."""
    out = {}
    for r in rows:
        k = key(r) if key else ""
        g = out.get(k)
        if g is None:
            g = out[k] = new_grid()
        _add(g, as_of, _date(r[C.F_FIRST_DISBURSEMENT]), _num(r[C.F_BALANCE]), _date(r["PaidInFullDate"]),
             _date(r["ChargeOffDate"]), _num(r["GrossChargeOffAmount"]), r[C.F_LOAN_STATUS].strip())
    return out


def by_industry(r):
    return r[C.F_SECTOR]


def add(grids, keys=None):
    """Sum of the grids of the given keys (all keys when None). Keys absent from grids contribute nothing."""
    tot = new_grid()
    for k in (grids if keys is None else keys):
        g = grids.get(k)
        if g is None:
            continue
        for m in YEAR_MEASURES + ("pif_v",):
            for y, v in g[m].items():
                _bump(tot[m], y, v)
        for c in COUNTERS:
            tot[c] += g[c]
    return tot


def _div(a, b):
    return a / b if b else None


def months_observed(year, as_of):
    """Months of the year covered by the data: 12 for a complete year; as_of.month for the AsOfDate's year (unless the
    AsOfDate is 31 December); None for a year after the AsOfDate."""
    if year < as_of.year:
        return 12
    if year > as_of.year:
        return None
    return 12 if (as_of.month, as_of.day) == (12, 31) else as_of.month


def rates(g, as_of, first_year=None, last_year=None):
    """Annual roll-forward and rates of grid g. Years run from the first year with any activity (or first_year) to
    the AsOfDate's year (or last_year). The balance is rolled from the first activity year, whatever first_year is."""
    active = [y for m in ("orig", "pif", "co") for y in g[m]]
    if not active:
        return {"years": [], "rows": []}
    start = min(active)
    last = last_year or as_of.year
    first = first_year or start
    rows, bal = [], 0.0
    for y in range(start, last + 1):
        opening = bal
        orig, pif, co = g["orig"].get(y, 0.0), g["pif"].get(y, 0.0), g["co"].get(y, 0.0)
        amt = g["co_amt"].get(y, 0.0)
        bal = opening + orig - co - pif
        if y < first:
            continue
        m = months_observed(y, as_of)
        rows.append({"year": y, "opening": opening, "orig": orig, "orig_n": g["orig_n"].get(y, 0),
                     "pif": pif, "pif_n": g["pif_n"].get(y, 0), "co": co, "co_n": g["co_n"].get(y, 0),
                     "co_amt": amt, "balance_end": bal,
                     "pif_rate": _div(pif, opening), "liq_rate": _div(co, opening), "severity": _div(amt, co),
                     "months": m, "partial": m is not None and m < 12,
                     "pif_dates_caveat": y < PIF_DATES_RELIABLE_FROM, "negative_opening": opening < 0})
    return {"years": [r["year"] for r in rows], "rows": rows}


def cumulative(g):
    """Cumulative prepayment by vintage: sum of payoffs (any year up to the AsOfDate) / the vintage's original amount."""
    out = []
    for v in sorted(g["orig"]):
        o = g["orig"][v]
        if not o:
            continue
        p = g["pif_v"].get(v, 0.0)
        out.append({"vintage": v, "orig": o, "loans": g["orig_n"].get(v, 0), "pif": p, "cum_pif": p / o,
                    "pif_dates_caveat": v < PIF_DATES_RELIABLE_FROM})
    return out


# ---------------------------------------------------------------- release-wide industry grid (SBA benchmark)
def _grid_path(folder):
    return C.CACHE_DIR / f"prepayment_grid_{Path(folder).name}.json"


def _signature(folder):
    files = S.source_files(folder)
    return [str(Path(folder).resolve())] + S._files_signature(files), files


def _encode(grids):
    return {k: {m: (g[m] if m in COUNTERS else {str(y): v for y, v in g[m].items()}) for m in g}
            for k, g in grids.items()}


def _decode(raw):
    return {k: {m: (v if m in COUNTERS else {int(y): x for y, x in v.items()}) for m, v in g.items()}
            for k, g in raw.items()}


def build_release_grid(folder, progress=print):
    """One streaming pass over a release: every eligible loan (source_data.exclusion_reason), grouped by industry.
    Holds only the per-industry year totals (no loan-level copy). Returns {"as_of", "industries": {name: grid}, ...}."""
    sig, files = _signature(folder)
    grids, as_of, records, excluded = {}, None, 0, {}
    for path in files:
        f, rd, h = S._reader(path)
        ix = {n: h.index(n) for n in (C.F_LOAN_STATUS, C.F_FIRST_DISBURSEMENT, C.F_BALANCE, "PaidInFullDate",
                                       "ChargeOffDate", "GrossChargeOffAmount", C.F_SECTOR, C.F_AS_OF)}
        i_st, i_fd, i_ga, i_p, i_c, i_ca, i_s, i_a = (ix[n] for n in (
            C.F_LOAN_STATUS, C.F_FIRST_DISBURSEMENT, C.F_BALANCE, "PaidInFullDate", "ChargeOffDate",
            "GrossChargeOffAmount", C.F_SECTOR, C.F_AS_OF))
        with f:
            for row in rd:
                records += 1
                reason = S.exclusion_reason(row[i_st], row[i_fd], row[i_p], row[i_c])
                if reason:
                    excluded[reason] = excluded.get(reason, 0) + 1
                    continue
                if as_of is None:
                    as_of = S.parse_date(row[i_a])
                g = grids.get(row[i_s])
                if g is None:
                    g = grids[row[i_s]] = new_grid()
                _add(g, as_of, S.parse_date(row[i_fd]), _num(row[i_ga]), _date(row[i_p]), _date(row[i_c]),
                     _num(row[i_ca]), row[i_st].strip())
        progress(f"  prepayment grid: {path.name} read")
    return {"version": GRID_CACHE_VERSION, "engine": ENGINE_VERSION, "signature": sig, "as_of": as_of.isoformat(),
            "records": records, "excluded": excluded, "industries": grids}


_RELEASE = {}


def release_grid(folder, progress=print):
    """The release grid, from memory, then the disk cache (validated by source signature and version), else built
    and cached. The cache is optional: any write failure leaves the result unaffected."""
    sig, _ = _signature(folder)
    key = json.dumps(sig)
    if key in _RELEASE:
        return _RELEASE[key]
    path = _grid_path(folder)
    data = None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("version") == GRID_CACHE_VERSION and raw.get("engine") == ENGINE_VERSION and raw.get("signature") == sig:
            raw["industries"] = _decode(raw["industries"])
            data = raw
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        data = None
    if data is None:
        data = build_release_grid(folder, progress)
        enc = dict(data, industries=_encode(data["industries"]))
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
        try:
            C.CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(enc, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass
    data["as_of_date"] = date.fromisoformat(data["as_of"])
    _RELEASE.clear()                                   # one release in memory at a time (memory guard)
    _RELEASE[key] = data
    return data


# ---------------------------------------------------------------- lender vs industry-matched benchmark
def lender_and_benchmark(rows, as_of, release):
    """Lender figures and the client-confirmed benchmark (C-8: all eligible SBA loans in the lender's industries,
    'N/A' included when the lender has such loans), from the same engine. Both sides use the lender's AsOfDate
    (the release's)."""
    lg = grid(rows, as_of, key=by_industry)
    industries = sorted(lg)
    lender = add(lg)
    bench = add(release["industries"], industries)
    missing = [k for k in industries if k not in release["industries"]]
    return {"engine": ENGINE_VERSION, "as_of": as_of.isoformat(), "industries": industries,
            "industries_missing_from_benchmark": missing,
            "lender": {"rates": rates(lender, as_of), "cumulative": cumulative(lender), "checks": _checks(lender)},
            "benchmark": {"rates": rates(bench, as_of), "cumulative": cumulative(bench), "checks": _checks(bench),
                          "population": "All eligible SBA 7(a) loans in the lender's industries"},
            "by_industry": {k: {"lender": rates(lg[k], as_of),
                                "benchmark": rates(release["industries"].get(k, new_grid()), as_of)}
                            for k in industries}}


def _checks(g):
    return {c: g[c] for c in COUNTERS}


# ---------------------------------------------------------------- dashboard payload (compact)
ROW_KEYS = ("year", "opening", "orig", "orig_n", "pif", "pif_n", "co", "co_n", "co_amt", "balance_end", "pif_rate",
            "liq_rate", "severity", "months", "partial", "pif_dates_caveat")


def _rows(res, first):
    return [{k: r[k] for k in ROW_KEYS} for r in res["rows"] if r["year"] >= first]


def panel(rows, as_of, release=None, benchmark_note=None):
    """Dashboard section: the lender's annual figures from its first disbursement year to the AsOfDate's year, the
    industry-matched benchmark for the same years (when release is given), each industry's figures for the last
    complete year, cumulative prepayment by vintage, and the data checks. Years before the lender's first vintage
    are not shown; the benchmark balance still rolls forward from its own first year."""
    lg = grid(rows, as_of, key=by_industry)
    lender = add(lg)
    if not lender["orig"]:
        return {"engine": ENGINE_VERSION, "available": False, "reason": "No loan disbursed on or before the AsOfDate."}
    first = min(lender["orig"])
    last_full = as_of.year if months_observed(as_of.year, as_of) == 12 else as_of.year - 1
    industries = sorted(lg)
    out = {"engine": ENGINE_VERSION, "available": True, "as_of": as_of.isoformat(), "first_year": first,
           "last_complete_year": last_full, "partial_year": None if last_full == as_of.year else
           {"year": as_of.year, "months": months_observed(as_of.year, as_of)},
           "lender": {"rows": _rows(rates(lender, as_of), first), "checks": _checks(lender)},
           "cumulative": [], "industries": [], "benchmark": None, "benchmark_note": benchmark_note}
    bench_g = None
    if release is not None:
        bench_g = add(release["industries"], industries)
        out["benchmark"] = {"rows": _rows(rates(bench_g, as_of), first), "checks": _checks(bench_g),
                            "loans": bench_g["loans"], "industries": len(industries),
                            "industries_missing": [k for k in industries if k not in release["industries"]],
                            "population": "All eligible SBA 7(a) loans in the lender's industries"}
    bcum = {c["vintage"]: c for c in cumulative(bench_g)} if bench_g else {}
    for c in cumulative(lender):
        b = bcum.get(c["vintage"])
        out["cumulative"].append(dict(c, bench_cum_pif=b["cum_pif"] if b else None,
                                      bench_orig=b["orig"] if b else None))
    out["industries"] = industry_rows(lg, as_of, last_full, release)
    return out


def sba_population(release, industries, industry, as_of):
    """The SBA-only industry section (client request 16 December 2026): the annual figures of the eligible SBA loans in
    one of the lender's industries, or in all of them (industry None: the combined loans, add() of the industry grids,
    exactly the benchmark of panel()). release: the industry grids of the SBA loans meeting the analysis criteria (the
    same object panel() uses, already built for the page). Years: the population's own, from its first activity year
    (rates()). loans / orig: every eligible loan of the population, including any first disbursed after the AsOfDate
    (date exceptions: counted here, in no year). Nothing is scanned or cached."""
    if industry is not None and industry not in industries:
        raise ValueError("The industry is not one of the lender's industries under the selected criteria.")
    g = add(release["industries"], industries) if industry is None else release["industries"].get(industry)
    if g is None or not g["loans"]:
        return {"engine": ENGINE_VERSION, "available": False, "industry": industry,
                "reason": "No eligible SBA 7(a) loans in this industry meet the selected criteria, so no rates or "
                          "annual figures are shown."}
    res = rates(g, as_of)
    return {"engine": ENGINE_VERSION, "available": True, "industry": industry, "as_of": as_of.isoformat(),
            "rows": [{k: r[k] for k in ROW_KEYS} for r in res["rows"]],
            "loans": g["loans"], "orig": sum(g["orig"].values()) + g["dx_disbursed_after_amt"],
            "date_exceptions": {"loans": g["dx_disbursed_after"], "orig": g["dx_disbursed_after_amt"]},
            "checks": _checks(g)}


def industry_rows(lg, as_of, year, release=None):
    """Each of the lender's industries with an opening balance in `year`: the lender's figures for that year and, when
    release is given, the same industry's SBA figures (all eligible SBA loans in it) for the same year. The same
    rates() roll-forward as the annual table; largest opening balance first."""
    out = []
    for k in sorted(lg):
        lr = {r["year"]: r for r in rates(lg[k], as_of)["rows"]}.get(year)
        if not lr or not lr["opening"]:
            continue
        br = None
        if release is not None and k in release["industries"]:
            br = {r["year"]: r for r in rates(release["industries"][k], as_of)["rows"]}.get(year)
        out.append({"name": k, "opening": lr["opening"], "pif": lr["pif"], "pif_n": lr["pif_n"],
                    "co": lr["co"], "co_n": lr["co_n"], "pif_rate": lr["pif_rate"],
                    "liq_rate": lr["liq_rate"], "severity": lr["severity"],
                    "bench_opening": br["opening"] if br else None,
                    "bench_pif_rate": br["pif_rate"] if br else None,
                    "bench_liq_rate": br["liq_rate"] if br else None,
                    "bench_severity": br["severity"] if br else None})
    out.sort(key=lambda r: -r["opening"])
    return out


def industry_year(rows, as_of, year, release=None):
    """The By-industry table for one selected year, on request (the dashboard stores only the last complete year).
    Years offered: the lender's first disbursement year to the AsOfDate's year, as in the annual table. Raises
    ValueError for any other year."""
    lg = grid(rows, as_of, key=by_industry)
    lender = add(lg)
    if not lender["orig"]:
        raise ValueError("No loan disbursed on or before the AsOfDate.")
    first = min(lender["orig"])
    if not first <= year <= as_of.year:
        raise ValueError(f"Year must be between {first} and {as_of.year}.")
    m = months_observed(year, as_of)
    return {"engine": ENGINE_VERSION, "year": year, "first_year": first, "last_year": as_of.year,
            "months": m, "partial": m < 12, "pif_dates_caveat": year < PIF_DATES_RELIABLE_FROM,
            "benchmark": release is not None, "industries": industry_rows(lg, as_of, year, release)}
