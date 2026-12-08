"""SBA benchmark analysis (Stream C, Priority 4 "Benchmark analysis"): the dashboard section "SBA static pool
(provisional)" built from the release-wide benchmark grid (webapp.benchmark_static_pool) and the pooled loan-age
curves (webapp.loan_age). PROVISIONAL: shown only when settings.ENABLE_PENDING_METHODOLOGY is on; never stored in a
saved analysis or an audit download (strip()).

No figure is calculated here that the validated modules do not already define:
  triangle      benchmark_static_pool.benchmark_triangle (= static_pool.compute's shape: ChargeOffsByVintage cells)
  loan age      loan_age.pooled_curves on that triangle (loan counts from the grid's orig_n)
  by vintage    sums of the triangle's own cells:
                  liquidation % ("original_amount")    = sum co_orig $ / orig $   (GrossApproval of charged-off loans,
                                                          as the prepayment section's liquidation rate)
                  liquidation % ("charge_off_amount")  = sum co $ / orig $        (GrossChargeOffAmount, the workbook's
                                                          loss measure; = the triangle's cumulative charge-off %)
                  gross charge-off %                   = sum co $ / orig $        (= co_cum)
                  loss severity                        = sum co $ / sum co_orig $ (None when nothing charged off)
  Charge-offs and payoffs dated after the AsOfDate are static-pool Date exceptions and are in no cell.

Open client questions are SETTINGS, not decisions (defaults below): Q-3 population, Q-4 liquidation measure, the
loan-age pooling options (loan_age.pooled_curves arguments). SETTINGS can be overridden, key by key, with the
environment variable FBX_BENCHMARK_TRIANGLE_SETTINGS (a JSON object); an unknown key or value is refused.
The grid covers every approval year (full history); under a filtering analysis horizon the section is still shown,
marked "Full history only" (as the prepayment benchmark, open decision U-7).
"""
import json
import os

from . import benchmark_static_pool as BSP
from . import loan_age as LA
from . import static_pool as SP

PAYLOAD_KEY = "benchmark_static_pool"
ENV_VAR = "FBX_BENCHMARK_TRIANGLE_SETTINGS"
SECTION_VERSION = "bsp-analysis-0.1 (provisional)"
LABEL = "Provisional — methodology pending client confirmation"
POPULATIONS = ("industry_matched", "all_sba")                       # Q-3
LIQUIDATION_MEASURES = ("original_amount", "charge_off_amount")    # Q-4
SETTINGS = {
    "population": "industry_matched",
    "liquidation_measure": "original_amount",
    "loan_age_method": "weighted_observed",
    "loan_age_include_partial": False,
    "loan_age_min_loans": 10,
    "loan_age_min_vintages": 5,
    "loan_age_first_vintage": None,
    "loan_age_last_vintage": None,
}


class SettingsError(ValueError):
    """An override in FBX_BENCHMARK_TRIANGLE_SETTINGS is refused (unknown key or value)."""


def _vintage(k, v):
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int) or not SP.FIRST <= v <= SP.LAST:
        raise SettingsError(f"{k} must be null or a year {SP.FIRST}..{SP.LAST}, not {v!r}")
    return v


def validate(overrides):
    """SETTINGS with the overrides applied, every value checked. Raises SettingsError."""
    if not isinstance(overrides, dict):
        raise SettingsError(f"{ENV_VAR} must be a JSON object")
    unknown = sorted(set(overrides) - set(SETTINGS))
    if unknown:
        raise SettingsError(f"unknown setting(s) {unknown}; allowed: {sorted(SETTINGS)}")
    s = dict(SETTINGS, **overrides)
    for k, allowed in (("population", POPULATIONS), ("liquidation_measure", LIQUIDATION_MEASURES),
                       ("loan_age_method", LA.METHODS)):
        if s[k] not in allowed:
            raise SettingsError(f"{k} must be one of {list(allowed)}, not {s[k]!r}")
    if not isinstance(s["loan_age_include_partial"], bool):
        raise SettingsError(f"loan_age_include_partial must be true or false, not {s['loan_age_include_partial']!r}")
    m = s["loan_age_min_loans"]
    if isinstance(m, bool) or not isinstance(m, int) or m < 0:
        raise SettingsError(f"loan_age_min_loans must be a whole number >= 0, not {m!r}")
    mv = s["loan_age_min_vintages"]
    if isinstance(mv, bool) or not isinstance(mv, int) or mv < 1:
        raise SettingsError(f"loan_age_min_vintages must be a whole number >= 1, not {mv!r}")
    a, b = (_vintage(k, s[k]) for k in ("loan_age_first_vintage", "loan_age_last_vintage"))
    if a is not None and b is not None and a > b:
        raise SettingsError("loan_age_first_vintage must not be after loan_age_last_vintage")
    return s


def effective_settings(environ=None):
    """SETTINGS with the JSON overrides of FBX_BENCHMARK_TRIANGLE_SETTINGS (read at each call). Raises SettingsError."""
    text = (os.environ if environ is None else environ).get(ENV_VAR, "").strip()
    if not text:
        return dict(SETTINGS)
    try:
        overrides = json.loads(text)
    except ValueError as e:
        raise SettingsError(f"{ENV_VAR} is not valid JSON: {e}") from None
    return validate(overrides)


def describe(s):
    """The settings in plain words (shown with every block)."""
    pop = ("industry-matched: all eligible SBA 7(a) loans in the lender's industries" if s["population"] ==
           "industry_matched" else "all eligible SBA 7(a) loans, every industry")
    liq = ("original gross amount of the loans charged off ÷ the vintage's original gross amount" if
           s["liquidation_measure"] == "original_amount" else
           "gross charge-off amount ÷ the vintage's original gross amount")
    rng = ""
    if s["loan_age_first_vintage"] or s["loan_age_last_vintage"]:
        rng = f"; vintages {s['loan_age_first_vintage'] or 'earliest'} to {s['loan_age_last_vintage'] or 'latest'}"
    pool = (("dollar-weighted pool of the vintages observed through each age" if s["loan_age_method"] ==
             "weighted_observed" else "simple average of each contributing vintage's own curve")
            + ("; the partial as-of year counts as observed" if s["loan_age_include_partial"] else
               "; complete calendar years only (the partial as-of year is excluded)")
            + f"; ages with fewer than {s['loan_age_min_loans']} loans are flagged"
            + f"; ages with fewer than {s['loan_age_min_vintages']} contributing vintages are not shown (calculated and "
              "retained)" + rng)
    return {"population": pop, "liquidation": liq, "pooling": pool}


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


# Historical indicators of the SBA prepayment loan-age rows (never of loss; same labels and meanings as Stream B)
PRE_2005_LABEL = "Includes pre-2005 vintages"
PRE_2005_TEXT = ("Includes pre-2005 vintages (informational): at least one contributing vintage was first disbursed "
                 "before 2005. The SBA data date every pre-2005 payoff as 2005, so for those vintages the cumulative "
                 "total is complete but the timing of early payoffs is approximate.")
UNDERSTATED_LABEL = "Payoffs dated 2005 \u2014 understated"
UNDERSTATED_TEXT = ("Payoffs dated 2005 \u2014 understated (warning): at this age at least one contributing vintage V "
                    "has V + age < 2005, i.e. its window ends before 2005; payoffs that occurred within that window are "
                    "recorded in 2005, so cumulative prepayment at this age is understated.")


def loan_age(tri, s):
    """loan_age.pooled_curves with the settings (calculation unchanged). Each age carries the two prepayment
    indicators and `suppressed` (fewer contributing vintages than loan_age_min_vintages: kept, not displayed)."""
    pc = LA.pooled_curves(tri, method=s["loan_age_method"], include_partial=s["loan_age_include_partial"],
                          min_loans=s["loan_age_min_loans"], first_vintage=s["loan_age_first_vintage"],
                          last_vintage=s["loan_age_last_vintage"])
    for a in pc["ages"]:
        pre = [y for y in a["vintages"] if y < SP.PIF_DATES_FROM]
        a["pre_2005_vintages"] = len(pre)
        a["includes_pre_2005_vintages"] = bool(pre)                     # informational
        # payoffs before PIF_DATES_FROM are dated PIF_DATES_FROM: a cumulative through V+k < PIF_DATES_FROM misses them
        a["payoffs_dated_2005_understated"] = any(y + a["age"] < SP.PIF_DATES_FROM for y in a["vintages"])  # warning
        a["suppressed"] = a["n_vintages"] < s["loan_age_min_vintages"]
    pc["min_vintages"] = s["loan_age_min_vintages"]
    pc["indicators"] = {"includes_pre_2005_vintages": {"label": PRE_2005_LABEL, "kind": "info", "text": PRE_2005_TEXT},
                        "payoffs_dated_2005_understated": {"label": UNDERSTATED_LABEL, "kind": "warning",
                                                           "text": UNDERSTATED_TEXT}}
    return pc


def _row(v):
    """One triangle row for the tables (dollar cells; % = $ / orig, as static_pool, is shown from these)."""
    return {"year": v["year"], "orig_mm": v["orig_mm"], "orig_n": v["orig_n"], "loans": v["loans"],
            "pif_mm": v["pif_mm"], "co_mm": v["co_mm"], "pif_cum": v["pif_cum"], "co_cum": v["co_cum"],
            "co_total_mm": v["co_total_mm"], "pif_n_total": sum(v["pif_n"]), "co_n_total": sum(v["co_n"]),
            "pif_timing_unreliable": v["year"] < SP.PIF_DATES_FROM}


def section(grid, lender_industries, s, horizon_filtered=False):
    """The payload section. grid: the release grid; lender_industries: the analysis' industry rows (Sector_Pick)."""
    industries = sorted(lender_industries) if s["population"] == "industry_matched" else None
    tri = BSP.benchmark_triangle(grid, industries)
    pop = tri["population"]
    vint = tri["vintages"]
    n_ind = len(pop["industries"]) if industries is not None else len(grid.names)
    dx = tri["date_exceptions"]
    return {
        "provisional": True, "label": LABEL, "version": SECTION_VERSION, "settings": s, "settings_text": describe(s),
        "population": {"kind": s["population"], "industries": n_ind,
                       "industries_missing": pop["industries_missing"],
                       "loans": sum(v["orig_n"] for v in vint), "orig_mm": sum(v["orig_mm"] for v in vint),
                       "loans_in_rows": pop["loans_in_rows"], "date_exception_loans": dx["orig_n"],
                       "date_exception_orig_mm": dx["orig_mm"], "excluded_loans": tri["excluded_loans"],
                       "description": describe(s)["population"]},
        "as_of": pop["as_of"], "years": tri["years"], "last_observed_year": tri["last_observed_year"],
        "pif_dates_from": tri["pif_dates_from"],
        "horizon_note": ("Full history only: the SBA benchmark grid has no approval-date dimension, so it covers every "
                         "approval year and is not restricted to the selected analysis horizon.")
        if horizon_filtered else None,
        "triangle": [_row(v) for v in sorted(vint, key=lambda r: -r["year"])],      # newest vintage first
        "by_vintage": by_vintage(tri, s["liquidation_measure"]),
        "loan_age": loan_age(tri, s),
    }


def build(folder, lender_industries, horizon_filtered=False, environ=None):
    """Section for a release folder: the grid from its release cache (never built per request once cached)."""
    try:
        s = effective_settings(environ)
    except SettingsError as e:
        return {"provisional": True, "label": LABEL, "error": f"Settings refused: {e}"}
    g = BSP.release_grid(folder, progress=lambda *_: None)
    return section(g, lender_industries, s, horizon_filtered)


def strip(payload):
    """The payload without the provisional section: what saved analyses and audit downloads receive."""
    if PAYLOAD_KEY not in payload:
        return payload
    return {k: v for k, v in payload.items() if k != PAYLOAD_KEY}
