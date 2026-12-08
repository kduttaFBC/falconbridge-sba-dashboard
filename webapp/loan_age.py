"""Stream B groundwork: cumulative prepayment and cumulative loss by loan age, pooled across vintages.

Input: one static-pool result, i.e. webapp.static_pool.compute's dict for a lender, or the same shape for the SBA
benchmark (webapp.benchmark_static_pool.benchmark_triangle, branch streamc-benchmark-triangles). Only these keys are
read: "years", "last_observed_year", and per vintage "year", "orig_mm", "pif_mm", "co_mm", "curve_pif", "curve_co",
"loans" (and "orig_n" when present). Nothing in the static pool, the workbook or any existing figure is changed.

Definitions (V = vintage = year of first disbursement; k = loan age in years since first disbursement; L = the
static pool's last observed year, the release's as-of year, which is a partial year unless the AsOfDate is Dec 31):
  cumulative prepayment $ of V through V+k = sum of V's paid-in-full $ (GrossApproval of loans paid in full) in
      calendar years <= V+k  (the same cells whose running % total is static_pool's curve_pif[k])
  cumulative loss $ of V through V+k = sum of V's gross charge-off $ (GrossChargeOffAmount) in calendar years
      V..V+k  (the same cells as static_pool's curve_co[k]; the workbook's charge-off % cells before year V are blank)
  Paid-in-full / charge-off dates after the AsOfDate are static_pool Date exceptions and are in no cell.

Pooling across vintages: APPROVED by FalconBridge on 8 December 2026 (decision 2: the existing cumulative loan-age
methodology, current defaults SETTINGS, min_vintages 5 included). The same settings apply to the bank (this module's
panel) and to the SBA benchmark (benchmark_analysis.loan_age): one source, effective_settings(). The options remain
parameters of pooled_curves:
  include_partial (default False): the last complete year C is L - 1; with include_partial=True, C = L (the partial
      as-of year counts as observed).  At age k, vintage V CONTRIBUTES iff V + k <= C and V is inside the vintage range.
      The contributing set shrinks as k grows (oldest vintages only at the longest ages).
  method="weighted_observed" (recommended default): value(k) = sum over contributing V of cumulative $ through V+k
      / sum over contributing V of original $ (dollar-weighted pool of the vintages observed through age k).
  method="simple_average": value(k) = unweighted mean over contributing V of that vintage's own curve value at k
      (static_pool curve_pif[k] / curve_co[k]); every vintage counts equally whatever its size.
  first_vintage / last_vintage (default None = no bound): inclusive vintage-year range filter.
  min_loans (default 10): each age reports the contributing loans; ages with fewer than min_loans loans are FLAGGED
      (below_min_loans=True), never dropped.
  max_age (default None): cut the curve at this age (otherwise it runs to the oldest contributing vintage's age).

Every age carries its audit trail: contributing vintages, loans, original $, both numerators $ (and, for
simple_average, each vintage's curve value), so each figure can be rebuilt by hand. Amounts are in $mm, as static_pool.
Loans per vintage: "orig_n" (loans in the triangle's Orig cell; benchmark grid) when present, else "loans" (the
lender's PerformanceSummary vintage count shown by static_pool); loan_counts={vintage: n} overrides both.
"""

import json

from . import methodology as M

METHODS = ("weighted_observed", "simple_average")

# Methodology settings: the APPROVED values (client decision 2, 8 December 2026), for the bank AND the SBA benchmark.
# Exploratory override (only with FBX_ENABLE_PENDING_METHODOLOGY=1; otherwise the variable is not read): the
# environment variable FBX_LOAN_AGE_SETTINGS, a JSON object with any of these keys, e.g.
#   FBX_LOAN_AGE_SETTINGS='{"method": "simple_average", "include_partial": true, "first_vintage": 2005}'
# Unknown keys and invalid values are refused (SettingsError) - never silently ignored. Overridden settings are
# labelled exploratory, never "confirmed".
SETTINGS = {"method": "weighted_observed", "include_partial": False, "min_loans": 10, "first_vintage": None,
            "last_vintage": None, "max_age": None, "min_vintages": 5}
# Display only (not a pooled_curves parameter): ages with fewer contributing vintages than min_vintages are calculated
# and kept in the payload (suppressed=True) but not charted or tabulated; every view says so.
DISPLAY_SETTINGS = ("min_vintages",)
SETTINGS_ENV = "FBX_LOAN_AGE_SETTINGS"
PROVISIONAL_LABEL = M.EXPLORATORY_LABEL        # settings other than the approved ones (exploratory override)
APPROVED_LABEL = M.APPROVED_LABEL


class SettingsError(ValueError):
    """An invalid FBX_LOAN_AGE_SETTINGS value."""


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def parse_settings(text=None):
    """Effective settings: SETTINGS overridden by the JSON object `text` (default: the FBX_LOAN_AGE_SETTINGS
    environment variable, read only with the pending switch on; unset or empty = the approved settings). Raises
    SettingsError with the reason when invalid."""
    text = M.env_override(SETTINGS_ENV) if text is None else text
    out = dict(SETTINGS)
    if not text.strip():
        return out
    try:
        over = json.loads(text)
    except ValueError as e:
        raise SettingsError(f"{SETTINGS_ENV} is not valid JSON: {e}") from None
    if not isinstance(over, dict):
        raise SettingsError(f"{SETTINGS_ENV} must be a JSON object, e.g. {{\"method\": \"simple_average\"}}")
    unknown = sorted(set(over) - set(SETTINGS))
    if unknown:
        raise SettingsError(f"{SETTINGS_ENV}: unknown setting(s) {', '.join(unknown)}; allowed: {', '.join(SETTINGS)}")
    for k, v in over.items():
        if k == "method" and v not in METHODS:
            raise SettingsError(f"{SETTINGS_ENV}: method must be one of {', '.join(METHODS)} (got {v!r})")
        if k == "include_partial" and not isinstance(v, bool):
            raise SettingsError(f"{SETTINGS_ENV}: include_partial must be true or false (got {v!r})")
        if k == "min_loans" and not (_int(v) and v >= 0):
            raise SettingsError(f"{SETTINGS_ENV}: min_loans must be a whole number >= 0 (got {v!r})")
        if k in ("first_vintage", "last_vintage") and v is not None and not (_int(v) and 1900 <= v <= 2100):
            raise SettingsError(f"{SETTINGS_ENV}: {k} must be null or a year (got {v!r})")
        if k == "min_vintages" and not (_int(v) and v >= 1):
            raise SettingsError(f"{SETTINGS_ENV}: min_vintages must be a whole number >= 1 (got {v!r})")
        if k == "max_age" and v is not None and not (_int(v) and v >= 0):
            raise SettingsError(f"{SETTINGS_ENV}: max_age must be null or a whole number >= 0 (got {v!r})")
    out.update(over)
    if out["first_vintage"] is not None and out["last_vintage"] is not None and out["first_vintage"] > out["last_vintage"]:
        raise SettingsError(f"{SETTINGS_ENV}: first_vintage ({out['first_vintage']}) is after last_vintage "
                            f"({out['last_vintage']})")
    return out


def effective_settings():
    """The loan-age settings in effect for the bank and the SBA benchmark alike (one source)."""
    return parse_settings()


def is_approved(cfg):
    return dict(cfg) == SETTINGS


def cumulative_mm(v, years, through):
    """(prepayment $mm, loss $mm) of one static-pool vintage row v through calendar year `through`."""
    p = sum(x for y, x in zip(years, v["pif_mm"]) if y <= through)
    c = sum(x for y, x in zip(years, v["co_mm"]) if v["year"] <= y <= through)
    return p, c


def pooled_curves(sp, method="weighted_observed", include_partial=False, min_loans=10, first_vintage=None,
                  last_vintage=None, max_age=None, loan_counts=None):
    """Pooled cumulative prepayment % and loss % by loan age k = 0..K from one static-pool result (see module doc)."""
    if method not in METHODS:
        raise ValueError(f"method must be one of {METHODS}")
    years, last = sp["years"], sp["last_observed_year"]
    complete = last if include_partial else last - 1
    vint = [v for v in sp["vintages"]
            if (first_vintage is None or v["year"] >= first_vintage)
            and (last_vintage is None or v["year"] <= last_vintage) and v["orig_mm"]]

    def n_loans(v):
        if loan_counts is not None:
            return loan_counts.get(v["year"], 0)
        return v["orig_n"] if "orig_n" in v else v["loans"]

    ages = []
    top = complete - min((v["year"] for v in vint), default=complete + 1)
    if max_age is not None:
        top = min(top, max_age)
    for k in range(top + 1):
        rows = [v for v in vint if v["year"] + k <= complete]
        orig = sum(v["orig_mm"] for v in rows)
        num = [cumulative_mm(v, years, v["year"] + k) for v in rows]
        num_p, num_c = sum(p for p, _ in num), sum(c for _, c in num)
        loans = sum(n_loans(v) for v in rows)
        a = {"age": k, "vintages": [v["year"] for v in rows], "n_vintages": len(rows), "loans": loans,
             "orig_mm": orig, "prepay_num_mm": num_p, "loss_num_mm": num_c,
             "below_min_loans": loans < min_loans}
        if method == "weighted_observed":
            a["prepay_pct"], a["loss_pct"] = num_p / orig, num_c / orig
        else:
            a["vintage_prepay_pct"] = {v["year"]: v["curve_pif"][k] for v in rows}
            a["vintage_loss_pct"] = {v["year"]: v["curve_co"][k] for v in rows}
            a["prepay_pct"] = sum(a["vintage_prepay_pct"].values()) / len(rows)
            a["loss_pct"] = sum(a["vintage_loss_pct"].values()) / len(rows)
        ages.append(a)
    return {"method": method, "include_partial": include_partial, "min_loans": min_loans,
            "first_vintage": first_vintage, "last_vintage": last_vintage, "max_age": max_age,
            "last_observed_year": last, "last_complete_year": complete,
            "vintages_in_range": [v["year"] for v in vint],
            "prepay_curve": [a["prepay_pct"] for a in ages], "loss_curve": [a["loss_pct"] for a in ages],
            "ages": ages}


def settings_text(cfg, last_observed_year):
    """The settings in plain words (shown under the figures)."""
    parts = ["Weighted by original amount" if cfg["method"] == "weighted_observed"
             else "Simple average of the vintages' own curves (every vintage counts equally)"]
    parts.append(f"partial year {last_observed_year} counted as observed" if cfg["include_partial"] else
                 "only vintages observed through the end of each year; partial year excluded")
    fv, lv = cfg["first_vintage"], cfg["last_vintage"]
    parts.append("all vintages" if fv is None and lv is None else f"vintages {fv if fv is not None else 'earliest'}"
                 f"\u2013{lv if lv is not None else 'latest'} only")
    parts.append(f"ages with fewer than {cfg['min_loans']} loans flagged as small samples")
    parts.append(f"ages with fewer than {cfg['min_vintages']} contributing vintages not shown")
    if cfg["max_age"] is not None:
        parts.append(f"ages up to {cfg['max_age']} years")
    return "; ".join(parts) + "."


# Historical data-quality indicators of the PREPAYMENT measure (charge-off dates are unaffected: never on loss). The
# release dates every paid-in-full before 2005 as 2005 (static_pool.PIF_DATES_FROM). Same wording as Stream C.
PRE_PIF_LABEL = "Includes pre-2005 vintages"
PIF_2005_LABEL = "Payoffs dated 2005 \u2014 understated"


def indicator_texts(pf=2005):
    """{key: (label, one-line explanation)} of the two indicators (informational, warning)."""
    return {"pre_pif_vintages": (PRE_PIF_LABEL.replace("2005", str(pf)),
                                 f"at least one contributing vintage was first disbursed before {pf}. The SBA data date "
                                 f"every pre-{pf} payoff as {pf}, so for those vintages the cumulative total is complete "
                                 f"but the timing of early payoffs is approximate."),
            "pif_dated_2005": (PIF_2005_LABEL.replace("2005", str(pf)),
                               f"at this age at least one contributing vintage V has V + age < {pf}, i.e. its window "
                               f"ends before {pf}; payoffs that occurred within that window are recorded in {pf}, so "
                               f"cumulative prepayment at this age is understated.")}


def age_ranges(ages):
    """[20, 21, 22, 30] -> 'Ages 20–22 and 30'; [34] -> 'Age 34'."""
    runs = []
    for k in sorted(ages):
        if runs and k == runs[-1][1] + 1:
            runs[-1][1] = k
        else:
            runs.append([k, k])
    parts = [f"{a}\u2013{b}" if b > a else str(a) for a, b in runs]
    return ("Ages " if len(ages) > 1 else "Age ") + (", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1
                                                    else parts[0])


def suppression_text(suppressed, min_vintages):
    if not suppressed:
        return None
    return (f"{age_ranges(suppressed)} not shown: fewer than {min_vintages} contributing vintages (setting). "
            "The figures are calculated and retained.")


def panel(sp, cfg=None, pif_dates_from=None):
    """Display block for one static-pool result (the dashboard payload's "static_pool"): pooled_curves with the
    effective settings, unchanged under "curves", plus the methodology label (approved, or exploratory when overridden), the settings used (and in plain words)
    and per-age flags:
      small_sample     = below_min_loans;
      pre_pif_vintages = (informational, prepayment only) a contributing vintage was first disbursed before
                         pif_dates_from; n_pre_pif_vintages counts them;
      pif_dated_2005   = (warning, prepayment only) a contributing vintage V has V + age < pif_dates_from: payoffs in
                         its window carry a pif_dates_from date, so cumulative prepayment at this age is understated;
      suppressed       = fewer contributing vintages than min_vintages (kept here, not displayed).
    Display only: never stored."""
    if not sp or "vintages" not in sp:
        return None
    cfg = effective_settings() if cfg is None else cfg
    pf = pif_dates_from or sp.get("pif_dates_from") or 2005
    curves = pooled_curves(sp, **{k: v for k, v in cfg.items() if k not in DISPLAY_SETTINGS})
    flags = []
    for a in curves["ages"]:
        early = [v for v in a["vintages"] if v < pf]
        flags.append({"small_sample": a["below_min_loans"], "pre_pif_vintages": bool(early),
                      "n_pre_pif_vintages": len(early),
                      "pif_dated_2005": any(v + a["age"] < pf for v in a["vintages"]),
                      "suppressed": a["n_vintages"] < cfg["min_vintages"]})
    suppressed = [a["age"] for a, f in zip(curves["ages"], flags) if f["suppressed"]]
    ok = is_approved(cfg)
    return {"provisional": not ok, "approved": ok, "label": M.label(ok), "settings": cfg,
            "settings_text": settings_text(cfg, curves["last_observed_year"]), "pif_dates_from": pf,
            "indicators": {k: {"label": l, "text": t} for k, (l, t) in indicator_texts(pf).items()},
            "suppressed_ages": suppressed, "suppression_text": suppression_text(suppressed, cfg["min_vintages"]),
            "curves": curves, "flags": flags}
