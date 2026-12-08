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

Pooling across vintages is an OPEN CLIENT QUESTION; the choice is a parameter, not a decision:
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

METHODS = ("weighted_observed", "simple_average")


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
