"""Multiple-lender comparison: the Executive Portfolio 'Performance Summary' for several lenders, side by side.

No financial logic lives here. Each lender's column is read unchanged from that lender's own dashboard payload
(analysis.compute, the same cached calculation as /dashboard for the same period, lender and threshold). Lenders are
never aggregated, and each lender keeps its OWN industry-matched SBA benchmark: the benchmark is matched to that
lender's industries, so benchmark figures differ from column to column. This module only selects and formats values,
using the same display rules as the dashboard's scorecard (dashboard.html, executive())."""
from urllib.parse import urlencode

MAX_LENDERS = 5

# (label, payload key, format, highlighted) - the dashboard scorecard's ROWS, in the same order
MEASURES = [("# of Loans Orig.", "loans", "int", False), ("Orig. Bal. ($)", "orig", "money", False),
            ("Average Balance ($)", "avg", "money", False), ("Est. # of Loans Outstanding", "active", "int", False),
            ("Est. Orig. Bal. of loans Outstanding ($)", "active_orig", "money", False),
            ("Avg. Loan Age (mths)", "age", "months", False), ("# of Loans Defaulted", "chgoff", "int", False),
            ("% Cum. Defaulted", "cum_def", "pct", True), ("% Loss Severity †", "severity", "pct", False),
            ("% Cum. Loss †", "cum_loss", "pct", False), ("PURCH(NOT C/O) (%)", "purch_pct", "pct", False)]
DIFF_KEYS = ("cum_def", "severity", "cum_loss")
# Lender Comparison tab: the measures analysts read first; the rest sit under "Additional statistics"
PRIMARY = ("loans", "orig", "avg", "active_orig", "cum_def", "severity", "cum_loss")


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def fmt(v, kind):
    """Same output as the dashboard's JS formatters (money / pct / int / months / pp)."""
    if not _num(v):
        return "n/a" if v == "n/a" else "–"
    if kind == "money":
        a = abs(v)
        return ("$%.2fB" % (v / 1e9) if a >= 1e9 else "$%.1fM" % (v / 1e6) if a >= 1e6
                else "$%.0fK" % (v / 1e3) if a >= 1e3 else "$%.0f" % v)
    if kind == "pct":
        return "%.2f%%" % (v * 100)
    if kind == "int":
        return f"{v:,}"
    if kind == "months":
        return "%.1f" % v
    if kind == "pp":
        return ("+" if v >= 0 else "−") + "%.2f pp" % abs(v * 100)
    raise ValueError(kind)


def lender_key(state, cert, name):
    """URL form of one lender: 'STATE|CERT|NAME' (name last, so a '|' in a name is preserved)."""
    return f"{state}|{cert or ''}|{name}"


def parse_lender(text):
    parts = (text or "").split("|", 2)
    if len(parts) != 3 or not parts[2].strip():
        return None
    return {"state": parts[0], "cert": parts[1], "name": parts[2]}


def column(payload, period, cert, query_threshold, extra=(), dashboard=None):
    """One lender's column: the scorecard cells of its own payload. extra: further query pairs of the lender's
    dashboard link (the analysis horizon); dashboard: a link to use instead (a saved analysis)."""
    c, B, BM = payload["criteria"], payload["bank"], payload["benchmark"]
    full, fy = B["full"]["total"]["total"], B["fy2000"]["total"]["total"]
    all_, std = BM["total"]["total"], BM["above"]["total"]
    pre = payload["insights"]["groups"]["total"].get("pre_fy2000_loans") or 0
    cmp_, comparable = payload["comparison"]["total"], fy["loans"] > 0

    def bench(row, k, kind):                     # the dashboard's benchVal: no loan age for the benchmark
        if k == "age":
            return "–"
        return fmt(row[k] if row["loans"] else None, kind)

    cells = {"full": {}, "fy": {}, "all": {}, "std": {}, "diff": {}}
    for _, k, kind, _ in MEASURES:
        cells["full"][k] = fmt(full[k], kind) if full["loans"] else "No loans"
        cells["fy"][k] = fmt(fy[k], kind) if fy["loans"] else "No loans"
        cells["all"][k] = bench(all_, k, kind)
        cells["std"][k] = bench(std, k, kind)
    for k in DIFF_KEYS:
        d = cmp_[k]["diff"] if k in cmp_ else None
        direction = "" if not _num(d) else "below SBA" if d < 0 else "above SBA" if d > 0 else ""
        cells["diff"][k] = {"value": fmt(d, "pp") if comparable else "Not comparable", "dir": direction if comparable else ""}
    dash = "/dashboard?" + urlencode([("period", period), ("name", c["bank_name"]), ("state", c["bank_state"]),
                                      ("cert", cert or "")] + [("threshold", str(query_threshold))] + list(extra))
    dash = dashboard or dash
    return {"name": c["bank_name"], "state": c["bank_state"], "cert": c["cert"], "location_ids": c["location_ids"],
            "resolution": payload["identity"]["resolution"], "pre": pre, "comparable": comparable,
            "bench_loans": all_["loans"], "bench_industries": payload["benchmark_population"]["industries"],
            "cells": cells, "dashboard": dash, "series": series(payload), "lending_years": lending_years(payload), "bench_rows": bench_rows(payload), "key": lender_key(c["bank_state"], cert, c["bank_name"]),
            **({"provisional_cre": payload["provisional_cre"]} if "provisional_cre" in payload else {})}


# ------------------------------------------------------------------ comparative charts
# Fixed categorical order (validated: lightness, chroma, CVD and normal-vision separation pass on the white surface;
# contrast below 3:1 is relieved by the HTML legend and the table under every chart). Colour follows the lender's
# position in the selection, so a lender keeps its colour on every chart.
COLORS = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac")
SMALL_SAMPLE = 10                    # dashboard convention: vintages with fewer than 10 bank loans are hollow markers


def _val(v):
    """A missing observation stays missing: 'n/a' / '' / None -> None (a gap), never 0."""
    return v if _num(v) else None


def series(payload):
    """One lender's chart series, read unchanged from its own payload:
      vintage   - PerformanceSummary vintage rows (bank full history; dashboard Vintages tab), rates only where the
                  lender has loans in that vintage;
      benchmark - the lender's OWN industry-matched SBA benchmark vintage rows, rates only where SBA has loans;
      annual    - Lending Activity originations by year of first disbursement (dashboard 'Originations over time'),
                  from the lender's first lending year to the release date; earlier years are absent (not zero)."""
    vint = payload["bank"]["full"]["total"]["vintage"]
    bench = payload["benchmark"]["total"]["vintage"]
    first = bench[0]["year"] if bench else None
    out = {"vintage": [], "benchmark": [], "annual": [], "pre_benchmark_loans": 0}
    for r in vint:
        if first is not None and r["year"] < first:
            out["pre_benchmark_loans"] += r["loans"] or 0
            continue
        has = bool(r["loans"])
        out["vintage"].append({"year": r["year"], "loans": r["loans"], "orig": r["orig"],
                               "cum_def": _val(r["cum_def"]) if has else None,
                               "cum_loss": _val(r["cum_loss"]) if has else None})
    for r in bench:
        has = bool(r["loans"])
        out["benchmark"].append({"year": r["year"], "loans": r["loans"],
                                 "cum_def": _val(r["cum_def"]) if has else None,
                                 "cum_loss": _val(r["cum_loss"]) if has else None})
    act = payload.get("activity") or {}
    if not act.get("empty"):
        out["annual"] = [{"year": m["period"], "loans": m["loans"], "gross": m["gross"], "partial": m.get("partial", False)}
                         for m in act.get("annual", [])]
    return out


def lending_years(payload):
    """First and last year of first disbursement with loans (Lending Activity annual rows), or None."""
    act = payload.get("activity") or {}
    years = [m["period"] for m in act.get("annual", []) if m["loans"]] if not act.get("empty") else []
    return (years[0], years[-1]) if years else None


# ------------------------------------------------------------------ benchmark comparison tab
# Loan categories: the dashboard's benchmark groups. Bank and SBA use the same period (approved FY2000 onward) and
# the same category (the bank threshold split for Standard / Small, as on the dashboard's Benchmark Analysis tab).
# Non-CRE / CRE are not offered: FalconBridge's method does not split the bank by loan term, so there is no
# like-for-like bank population (the dashboard shows those groups for the SBA benchmark only).
BENCH_GROUPS = (("total", "All loans"), ("above", "Standard"), ("below", "Small"))
# Stream D (approved at 120 months, 8 December 2026; live comparisons only): Non-CRE / CRE are offered when every
# column's payload holds the bank CRE / Non-CRE split (analysis._extend_cre). Saved analyses never hold it, so a saved
# comparison is unchanged.
CRE_GROUPS = ("noncre", "cre")


def bench_groups(columns):
    """The loan categories of the comparison: BENCH_GROUPS, plus Non-CRE / CRE (labelled with their term threshold)
    when every column carries the provisional split."""
    cre = [c.get("provisional_cre") for c in columns]
    if not columns or not all(cre):
        return BENCH_GROUPS
    return BENCH_GROUPS + tuple((g, cre[0]["names"][g]) for g in CRE_GROUPS)


BENCH_MEASURES = (("cum_def", "% Cum. Defaulted"), ("severity", "% Loss Severity †"), ("cum_loss", "% Cum. Loss †"))


def bench_rows(payload):
    """{group: {"bank_loans", "sba_loans", "small", measures: {k: {actual, bench, var, dir}}}} from the payload's
    existing comparison[group] values (bank FY2000 onward vs the lender's own industry-matched benchmark)."""
    out = {}
    for g in [g for g, _ in BENCH_GROUPS] + ([g for g in CRE_GROUPS] if "provisional_cre" in payload else []):
        bl = payload["bank"]["fy2000"][g]["total"]["loans"]
        sl = payload["benchmark"][g]["total"]["loans"]
        m = {}
        for k, _ in BENCH_MEASURES:
            x = payload["comparison"][g][k]
            d = x["diff"] if bl and sl else None
            m[k] = {"actual": fmt(x["bank"], "pct") if bl else "No matching loans",
                    "bench": fmt(x["sba"], "pct") if sl else "No SBA loans",
                    "var": fmt(d, "pp") if _num(d) else "–",
                    "dir": "" if not _num(d) else "below SBA" if d < 0 else "above SBA" if d > 0 else ""}
        out[g] = {"bank_loans": bl, "sba_loans": sl, "small": 0 < bl < SMALL_SAMPLE, "measures": m}
    return out


# ------------------------------------------------------------------ Step 7: analysis horizon and saved analyses
def scope(h):
    """Period wording of a comparison: Full history, or the selected approval window (the same wording as the
    dashboard and the workbook's Threshold_Analysis). The window is identical in every column by construction."""
    v, yrs = ("first disbursed", "disbursement years") if (h or {}).get("basis") == "disbursement" else ("approved", "approval years")
    if not h or not h.get("filter"):
        return {"filter": False, "full": "Full history", "fy": "FY2000 onward", "fy_short": "FY2000+",
                "full_long": f"Bank: every loan in the lender's full history (all {yrs}), as on the dashboard's "
                             "Performance Summary.",
                "fy_long": f"Bank: loans {v} FY2000 onward, the population used in every benchmark comparison.",
                "bench_period": f"loans {v} FY2000 onward", "line": "Full available history"}
    s, e = h["start"], h["end"]
    fs = max(s, "1999-10-01")
    return {"filter": True, "full": "Selected period", "fy": "Selected period, FY2000 onward", "fy_short": f"{fs[:4]}+",
            "full_long": f"Bank: loans {v} {s} to {e} (analysis horizon {h['label']}), as on each lender's "
                         f"dashboard for the same horizon.",
            "fy_long": f"Bank: loans {v} {fs} to {e}, the selected period's FY2000-onward part, used in every "
                       f"benchmark comparison.",
            "bench_period": f"loans {v} {fs} to {e}", "line": h.get("description") or f"{h['label']}: loans "
                                                                                          f"{v} {s} to {e}"}


def _short(v):
    return str(v).split(" (")[0] if v is not None else "not recorded"


# (field, value of a basis, explanation shown when the analyses differ)
_FIELDS = (
    ("SBA FOIA release", lambda b: (b["release"]["period"], tuple(f.get("sha256") for f in b["release"]["files"])),
     lambda b: f"{b['release']['period']} ({len(b['release']['files'])} source files)",
     "Different SBA FOIA releases (or different source files for the same release) contain different loans, statuses "
     "and charge-offs; their figures are not on the same data."),
    ("Reporting date", lambda b: b["release"]["as_of"], lambda b: b["release"]["as_of"] or "not recorded",
     "Performance is observed through different dates. Cumulative default and loss rates grow with time, so rates "
     "observed to different dates are not comparable."),
    ("Approval window", lambda b: (b["horizon"]["filter"], b["horizon"]["start"], b["horizon"]["end"]),
     lambda b: (f"{b['horizon']['label']}: "
                f"{'first disbursed' if b['horizon'].get('basis') == 'disbursement' else 'approved'} "
                f"{b['horizon']['start']} to {b['horizon']['end']}"
                if b["horizon"]["filter"] else b["horizon"]["label"]),
     "The analyses cover loans approved in different periods (different loan cohorts, different ages); their rates "
     "describe different populations. A relative horizon is compared by the dates it resolved to when saved."),
    ("Analysis criteria (date basis, loan segment, N/A industry)",
     lambda b: ((b["horizon"]["basis"], b["horizon"]["segment"], b["horizon"]["include_na"])
                if b["horizon"].get("basis") == "disbursement" else ("approval",)),     # earlier criteria: explicit
     lambda b: (f"FirstDisbursementDate; {b['horizon'].get('segment', 'total')}; N/A "
                f"{'included' if b['horizon'].get('include_na') else 'excluded'}"
                if b["horizon"].get("basis") == "disbursement" else "ApprovalDate horizon (earlier criteria)"),
     "The analyses select loans by different criteria (date basis, Standard / Small segment or the N/A industry "
     "option); their figures describe different populations."),
    ("Original loan balance threshold", lambda b: b["threshold"],
     lambda b: f"${b['threshold']:,}" if isinstance(b["threshold"], int) else "not recorded",
     "The Standard / Small loan categories and the Standard benchmark split at different amounts."),
    ("Calculation and benchmark methodology", lambda b: (b["calculation_version"],) + tuple(
        (b.get("versions") or {}).get(k) for k in ("generator", "financial_methodology", "data_quality_classification",
                                                    "horizon_methodology", "dashboard")),
     lambda b: f"{_short((b.get('versions') or {}).get('dashboard'))} / {_short((b.get('versions') or {}).get('generator'))}"
               f" / {_short((b.get('versions') or {}).get('financial_methodology'))}",
     "The figures were calculated with different methodology or software versions (benchmark matching, financial "
     "definitions, data-quality classification or horizon rules); they are not on the same basis. Saved figures are "
     "never recalculated to make them match."),
)


def compatibility(items):
    """items: [{"id", "title", "basis"}]. Compatible only when every field is identical and recorded; nothing is
    normalised. Returns {"ok", "rows": [{"field", "cells", "same", "why"}], "reasons": [...]}."""
    rows, reasons = [], []
    for field, key, show, why in _FIELDS:
        keys = [key(x["basis"]) for x in items]
        unknown = any(k is None or "not recorded" in str(k) or (isinstance(k, tuple) and None in k) for k in keys)
        same = len({json_key(k) for k in keys}) == 1 and not unknown
        rows.append({"field": field, "cells": [show(x["basis"]) for x in items], "same": same,
                     "why": "" if same else ("Not recorded for at least one analysis, so it cannot be established "
                                             "that they match. " if unknown else "") + why})
        if not same:
            reasons.append(field)
    empty = [x["title"] for x in items if x["basis"].get("empty")]
    if empty:
        reasons.append("No loans in the selected period")
        rows.append({"field": "Analysed population", "cells": ["no loans" if x["basis"].get("empty") else "loans"
                                                                for x in items], "same": False,
                     "why": "An analysis with no loans in its period has no figures to compare."})
    return {"ok": not reasons, "rows": rows, "reasons": reasons}


def json_key(k):
    import json
    return json.dumps(k, sort_keys=True, default=str)


# ------------------------------------------------------------------ pending methodology: cumulative by loan age
LOAN_AGE_MEASURES = (("prepay_pct", "Cumulative prepayment % by loan age", True),
                     ("loss_pct", "Cumulative loss % by loan age (gross charge-offs)", False))


def vintage_range(years):
    """'2005–2020 (16)': the contributing vintages of one loan age."""
    return f"{years[0]}–{years[-1]} ({len(years)})" if years else "none (0)"


def loan_age(columns):
    """Cumulative prepayment / loss by loan age, each lender read unchanged from its own loan-age block (column
    "_loan_age", set only while the approved methodology is on: settings.APPROVED_METHODOLOGY); None otherwise. One table per
    measure: rows = age (up to the oldest age any lender shows), columns = lenders; an age a lender has not reached
    is a gap, never zero; an age below that lender's min_vintages shows "suppressed (n vintages)", is not charted and
    is disclosed per lender. Prepayment cells carry the two historical data-quality indicators; loss cells never do."""
    blocks = [c.get("_loan_age") for c in columns]
    if not any(blocks):
        return None
    ref = next(b for b in blocks if b)
    shown = lambda b, k: k < len(b["flags"]) and not b["flags"][k]["suppressed"]       # noqa: E731
    top = max((k + 1 for b in blocks if b for k in range(len(b["flags"])) if shown(b, k)), default=0)
    measures = []
    for key, title, pif in LOAN_AGE_MEASURES:
        rows = []
        for k in range(top):
            cells = []
            for b in blocks:
                if not b or k >= len(b["curves"]["ages"]):
                    cells.append(None)
                    continue
                a, f = b["curves"]["ages"][k], b["flags"][k]
                cells.append({"value": fmt(a[key], "pct"), "n_vintages": a["n_vintages"], "loans": f"{a['loans']:,}",
                              "range": vintage_range(a["vintages"]), "small": f["small_sample"],
                              "suppressed": f["suppressed"],
                              "info": pif and f["pre_pif_vintages"], "warn": pif and f["pif_dated_2005"]})
            rows.append({"age": k, "cells": cells})
        measures.append({"key": key, "title": title, "rows": rows, "pif": pif})

    def series(b, m):
        return [b["curves"]["ages"][k][m] if shown(b, k) else None for k in range(min(top, len(b["flags"])))] if b else []
    chart = {"ages": list(range(top)), "min_loans": ref["settings"]["min_loans"], "pif_dates_from": ref["pif_dates_from"],
             "labels": {k: v["label"] for k, v in ref["indicators"].items()},
             "lenders": [{"name": c["name"], "color": c["color"],
                          **{m: series(b, m) for m, _, _ in LOAN_AGE_MEASURES},
                          "loans": [a["loans"] for a in b["curves"]["ages"]] if b else [],
                          "n_vintages": [a["n_vintages"] for a in b["curves"]["ages"]] if b else [],
                          "small": [f["small_sample"] for f in b["flags"]] if b else [],
                          "info": [f["pre_pif_vintages"] for f in b["flags"]] if b else [],
                          "warn": [f["pif_dated_2005"] for f in b["flags"]] if b else []}
                         for c, b in zip(columns, blocks)]}
    flags = [f for b in blocks if b for f in b["flags"] if not f["suppressed"]]
    return {"label": ref["label"], "settings_text": ref["settings_text"], "settings": ref["settings"],
            "pif_dates_from": ref["pif_dates_from"], "min_loans": ref["settings"]["min_loans"],
            "indicators": ref["indicators"],
            "any_info": any(f["pre_pif_vintages"] for f in flags), "any_warn": any(f["pif_dated_2005"] for f in flags),
            "any_small": any(f["small_sample"] for f in flags),
            "suppression": [{"name": c["name"], "text": b["suppression_text"]} for c, b in zip(columns, blocks)
                            if b and b["suppression_text"]],
            "measures": measures, "chart": chart}
