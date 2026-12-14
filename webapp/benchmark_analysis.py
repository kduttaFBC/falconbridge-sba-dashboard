"""SBA benchmark analysis (Stream C, Priority 4 "Benchmark analysis"): the dashboard section "SBA static pool" built
from the release-wide benchmark grid (webapp.benchmark_static_pool) and the pooled loan-age curves (webapp.loan_age).

Status (client decisions of 8 December 2026, webapp/methodology.py): the SBA prepayment and charge-off triangles and the
SBA loan-age curves are APPROVED (decision 3: population = the lender's industries, N/A excluded per decision 1); shown
on live dashboards while settings.APPROVED_METHODOLOGY is on. The liquidation / gross charge-off / loss severity by
vintage table and its liquidation measure remain PROVISIONAL (Q-4 outstanding): present only with the pending switch
on. Never stored in a saved analysis or an audit download (strip()).

No figure is calculated here that the validated modules do not already define:
  triangle      benchmark_static_pool.benchmark_triangle (= static_pool.compute's shape: ChargeOffsByVintage cells)
  loan age      loan_age.panel on that triangle (loan counts from the grid's orig_n) - the SAME function and the SAME
                settings (loan_age.effective_settings) as the bank's loan-age section, so bank and SBA always pool
                alike and carry the same indicator keys (pre_pif_vintages, pif_dated_2005; the cut-off year is the
                triangle's pif_dates_from, not a constant)
  by vintage    (Q-4, pending only) sums of the triangle's own cells:
                  liquidation % ("original_amount")    = sum co_orig $ / orig $
                  liquidation % ("charge_off_amount")  = sum co $ / orig $
                  gross charge-off %                   = sum co $ / orig $        (= co_cum)
                  loss severity                        = sum co $ / sum co_orig $ (None when nothing charged off)
  Charge-offs and payoffs dated after the AsOfDate are static-pool Date exceptions and are in no cell.

SETTINGS (approved population; the Q-4 liquidation measure default) can be overridden key by key with the environment
variable FBX_BENCHMARK_TRIANGLE_SETTINGS (a JSON object; read only with the pending switch on; an unknown key or value
is refused). Loan-age pooling settings are NOT set here: they are the bank's (FBX_LOAN_AGE_SETTINGS).
The grid covers every approval year (full history); under a filtering analysis horizon the section is still shown,
marked "Full history only" (as the prepayment benchmark, open decision U-7).
"""
import json

from . import benchmark_static_pool as BSP
from . import loan_age as LA
from . import methodology as M
from . import static_pool as SP

PAYLOAD_KEY = "benchmark_static_pool"
ENV_VAR = "FBX_BENCHMARK_TRIANGLE_SETTINGS"
SECTION_VERSION = "bsp-analysis-1.0"
LABEL = M.APPROVED_LABEL
Q4_LABEL = M.PENDING_LABEL
POPULATIONS = ("industry_matched", "all_sba")                       # approved: industry_matched
LIQUIDATION_MEASURES = ("original_amount", "charge_off_amount")    # Q-4 (outstanding)
SETTINGS = {"population": "industry_matched", "liquidation_measure": "original_amount"}
APPROVED = {"population": "industry_matched"}


class SettingsError(ValueError):
    """An override in FBX_BENCHMARK_TRIANGLE_SETTINGS is refused (unknown key or value)."""


def validate(overrides):
    """SETTINGS with the overrides applied, every value checked, plus the shared loan-age settings under "loan_age".
    Raises SettingsError."""
    if not isinstance(overrides, dict):
        raise SettingsError(f"{ENV_VAR} must be a JSON object")
    la = sorted(k for k in overrides if k.startswith("loan_age"))
    if la:
        raise SettingsError(f"{la}: the SBA loan-age pooling uses the bank's settings (one source); set them with "
                            f"{LA.SETTINGS_ENV}")
    unknown = sorted(set(overrides) - set(SETTINGS))
    if unknown:
        raise SettingsError(f"unknown setting(s) {unknown}; allowed: {sorted(SETTINGS)}")
    s = dict(SETTINGS, **overrides)
    for k, allowed in (("population", POPULATIONS), ("liquidation_measure", LIQUIDATION_MEASURES)):
        if s[k] not in allowed:
            raise SettingsError(f"{k} must be one of {list(allowed)}, not {s[k]!r}")
    s["loan_age"] = LA.effective_settings()
    return s


def effective_settings(environ=None):
    """SETTINGS with the JSON overrides of FBX_BENCHMARK_TRIANGLE_SETTINGS (read at each call, pending switch on only)
    and the shared loan-age settings. Raises SettingsError."""
    text = M.env_override(ENV_VAR, environ).strip()
    if not text:
        return validate({})
    try:
        overrides = json.loads(text)
    except ValueError as e:
        raise SettingsError(f"{ENV_VAR} is not valid JSON: {e}") from None
    return validate(overrides)


def is_approved(s):
    return s["population"] == APPROVED["population"] and LA.is_approved(s["loan_age"])


def describe(s, last_observed_year=None, na_excluded=False, q4=False):
    """The settings in plain words (shown with every block). The pooling wording is the bank's (loan_age)."""
    pop = (("industry-matched: all eligible SBA 7(a) loans in the lender's industries"
            + (" other than N/A and missing NAICS" if na_excluded else "")) if s["population"] == "industry_matched"
           else "all eligible SBA 7(a) loans, every industry")
    out = {"population": pop, "pooling": LA.settings_text(s["loan_age"], last_observed_year)}
    if q4:
        out["liquidation"] = ("original gross amount of the loans charged off \u00f7 the vintage's original gross amount"
                              if s["liquidation_measure"] == "original_amount" else
                              "gross charge-off amount \u00f7 the vintage's original gross amount")
    return out


def _div(a, b):
    return a / b if b else None


def by_vintage(tri, measure):
    """Liquidation, gross charge-off and loss severity by vintage from the triangle's own cells, newest first."""
    out = []
    for v in sorted(tri["vintages"], key=lambda r: -r["year"]):
        orig, co, co_orig = v["orig_mm"], sum(v["co_mm"]), sum(v["co_orig_mm"])
        out.append({"year": v["year"], "orig_mm": orig, "orig_n": v["orig_n"], "co_mm": co, "co_orig_mm": co_orig,
                    "co_n": sum(v["co_n"]), "pif_mm": sum(v["pif_mm"]), "pif_n": sum(v["pif_n"]),
                    "liq_pct": _div(co_orig if measure == "original_amount" else co, orig),
                    "co_pct": _div(co, orig), "severity": _div(co, co_orig), "pif_cum": v["pif_cum"],
                    "pif_timing_unreliable": v["year"] < SP.PIF_DATES_FROM})
    return out


def loan_age(tri, s):
    """The bank's loan_age.panel on the SBA triangle, with the shared settings and the triangle's own payoff-dating
    cut-off year (calculation and flags identical to the bank's section)."""
    return LA.panel(tri, s["loan_age"], pif_dates_from=tri["pif_dates_from"])


def _row(v):
    """One triangle row for the tables (dollar cells; % = $ / orig, as static_pool, is shown from these)."""
    return {"year": v["year"], "orig_mm": v["orig_mm"], "orig_n": v["orig_n"], "loans": v["loans"],
            "pif_mm": v["pif_mm"], "co_mm": v["co_mm"], "pif_cum": v["pif_cum"], "co_cum": v["co_cum"],
            "co_total_mm": v["co_total_mm"], "pif_n_total": sum(v["pif_n"]), "co_n_total": sum(v["co_n"]),
            "pif_timing_unreliable": v["year"] < SP.PIF_DATES_FROM}


def section(grid, lender_industries, s, horizon_filtered=False, na_excluded=False, q4=False):
    """The payload section. grid: the release grid; lender_industries: the industries of the benchmark population (the
    analysis' industry rows, N/A and missing NAICS already removed when na_excluded). q4: add the provisional
    liquidation / charge-off by vintage table (pending switch only)."""
    industries = sorted(lender_industries) if s["population"] == "industry_matched" else None
    tri = BSP.benchmark_triangle(grid, industries)
    pop = tri["population"]
    vint = tri["vintages"]
    n_ind = len(pop["industries"]) if industries is not None else len(grid.names)
    dx = tri["date_exceptions"]
    ok = is_approved(s)
    shown = {k: v for k, v in s.items() if q4 or k != "liquidation_measure"}
    text = describe(s, tri["last_observed_year"], na_excluded and industries is not None, q4)
    out = {
        "provisional": not ok, "approved": ok, "label": M.label(ok), "version": SECTION_VERSION, "settings": shown,
        "settings_text": text,
        "population": {"kind": s["population"], "industries": n_ind, "industry_list": pop["industries"],
                       "na_excluded": bool(na_excluded and industries is not None),
                       "industries_missing": pop["industries_missing"],
                       "loans": sum(v["orig_n"] for v in vint), "orig_mm": sum(v["orig_mm"] for v in vint),
                       "loans_in_rows": pop["loans_in_rows"], "date_exception_loans": dx["orig_n"],
                       "date_exception_orig_mm": dx["orig_mm"], "excluded_loans": tri["excluded_loans"],
                       "description": text["population"]},
        "as_of": pop["as_of"], "years": tri["years"], "last_observed_year": tri["last_observed_year"],
        "pif_dates_from": tri["pif_dates_from"],
        "horizon_note": ("Full history only: the SBA benchmark grid has no approval-date dimension, so it covers every "
                         "approval year and is not restricted to the selected analysis horizon.")
        if horizon_filtered else None,
        "triangle": [_row(v) for v in sorted(vint, key=lambda r: -r["year"])],      # newest vintage first
        "loan_age": loan_age(tri, s),
    }
    if q4:                                     # Q-4 outstanding: provisional, pending switch only
        out["q4"] = {"label": Q4_LABEL, "liquidation_measure": s["liquidation_measure"]}
        out["by_vintage"] = by_vintage(tri, s["liquidation_measure"])
    return out


def build(folder, lender_industries, horizon_filtered=False, environ=None, na_excluded=False, q4=False, grid=None):
    """Section for a release folder: the grid from its release cache (never built per request once cached), or the
    given grid (consolidated criteria: the selected SBA loans, sba_sources.bsp_grid)."""
    try:
        s = effective_settings(environ)
    except (SettingsError, LA.SettingsError) as e:
        return {"provisional": True, "approved": False, "label": M.EXPLORATORY_LABEL,
                "error": f"Settings refused: {e}"}
    g = grid if grid is not None else BSP.release_grid(folder, progress=lambda *_: None)
    return section(g, lender_industries, s, horizon_filtered, na_excluded, q4)


def strip(payload):
    """The payload without the provisional section: what saved analyses and audit downloads receive."""
    if PAYLOAD_KEY not in payload:
        return payload
    return {k: v for k, v in payload.items() if k != PAYLOAD_KEY}
