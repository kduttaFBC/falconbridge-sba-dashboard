"""R-5: exclude loans without a usable NAICS industry from the industry-analysis views and from the SBA industry
comparisons, keeping every portfolio-level total. APPROVED by FalconBridge on 8 December 2026 (client decision 1:
"exclude N/A NAICS (and missing) from industry analysis and from SBA industry comparisons; industry percentages use
classified loans"). Shown on live dashboards while settings.APPROVED_METHODOLOGY is on (FBX_APPROVED_METHODOLOGY=0,
the kill switch, restores the confirmed views). FBX_NAICS_SETTINGS (exploratory) is read only with the pending switch.

What is excluded (industry rows are keyed by NaicsDescription, so the test is on it):
  * "N/A"     - NaicsDescription is "N/A" (config.NA_SECTOR). fix_foia.py writes "N/A" for every blank NaicsCode, so
                this is the "no NAICS code" industry the dashboard labels "Not classified (no NAICS code)".
  * "missing" - NaicsDescription blank. No eligible loan of the 2026-06-30 or 2026-09-30 releases has one; kept so a
                future release cannot slip one through.

How: a FILTER at the payload-building layer. No calculation module is called differently and no confirmed figure is
changed: the excluded rows are removed from copies of the industry sections of an already computed dashboard payload,
the excluded totals are the sums of those removed rows (or, for the prepayment table, of the same engine's per-industry
grids, prepayment.grid), and each affected view carries a reconciling line: classified + excluded = portfolio total.
The SBA industry comparisons use the same engines on the lender's industries other than N/A (prepayment.add over the
release grid; benchmark_static_pool.benchmark_triangle via analysis.benchmark_static_pool).

INVENTORY (below) lists every industry view and industry-matched SBA calculation, and whether it excludes N/A.
Never applied to (deliberately, open confirmation point): the confirmed "All SBA 7(a)" industry-matched benchmark
population of the Benchmark tab and Executive scorecard (reproduced by the Excel workbook), portfolio totals, the Excel
workbook, saved analyses (saved.save refuses a payload carrying PAYLOAD_KEY), audit downloads, loan drill-downs.
Only the live /dashboard page asks for it (display_payload); the cached AN.compute payload is never modified.
"""
import copy
import json
import threading
from collections import OrderedDict

from . import generator_bridge as GB
from . import prepayment as PP
from . import methodology as M

C, HZ = GB.GC, GB.HZ
PAYLOAD_KEY = "provisional_naics"
LABEL = M.APPROVED_LABEL
VERSION = "naics-exclusion-1.0"

EXCLUDE_CHOICES = ("N/A", "missing")
SCOPE_CHOICES = ("industries_tab", "lending_activity", "prepayment_industry", "insights")
SCOPE_NAMES = {"industries_tab": "Portfolio Analysis > Industries",
               "lending_activity": "Lending Activity industry tables, five largest industries and concentration chart",
               "prepayment_industry": "Prepayments & liquidations industry table",
               "insights": "Executive Portfolio industry observation"}
DENOMINATORS = ("classified", "total")
BENCH_MATCH = ("unchanged", "exclude_na")
# The APPROVED settings (client decision 1, 8 December 2026).
DEFAULTS = {"exclude": ["N/A", "missing"], "scope": list(SCOPE_CHOICES), "share_denominator": "classified",
            "benchmark_industry_match": "exclude_na"}
APPROVED_SETTINGS = DEFAULTS

# Additive measures of an industry row (threshold_analysis block); their sum over every industry is the total row.
ADDITIVE = ("loans", "orig", "guar", "unguar", "active", "active_orig", "age_loans", "age_excluded", "chgoff",
            "chgoff_orig", "chgoff_amt", "pif_orig", "purch_orig")
# Additive measures of a prepayment annual row (prepayment.rates) and of a Lending Activity industry-year cell.
PP_ADDITIVE = ("opening", "orig", "orig_n", "pif", "pif_n", "co", "co_n", "co_amt", "balance_end")
LA_ADDITIVE = ("loans", "gross", "unguar")


class SettingsError(ValueError):
    pass


def parse_settings(text):
    """FBX_NAICS_SETTINGS: a JSON object overriding DEFAULTS key by key. Unknown keys and values are refused."""
    out = copy.deepcopy(DEFAULTS)
    t = (text or "").strip()
    if not t:
        return out
    try:
        given = json.loads(t)
    except ValueError as e:
        raise SettingsError(f"not valid JSON ({e})") from None
    if not isinstance(given, dict):
        raise SettingsError("must be a JSON object")
    unknown = sorted(set(given) - set(DEFAULTS))
    if unknown:
        raise SettingsError(f"unknown setting(s) {unknown}; allowed: {sorted(DEFAULTS)}")
    for key, choices in (("exclude", EXCLUDE_CHOICES), ("scope", SCOPE_CHOICES)):
        if key in given:
            v = given[key]
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise SettingsError(f"{key} must be a list of strings")
            bad = [x for x in v if x not in choices]
            if bad or len(set(v)) != len(v):
                raise SettingsError(f"{key} {v!r} not valid: each value once, from {list(choices)}")
            if key == "exclude" and not v:
                raise SettingsError("exclude must name at least one of " + str(list(EXCLUDE_CHOICES)))
            out[key] = [x for x in choices if x in v]                 # canonical order
    for key, choices in (("share_denominator", DENOMINATORS), ("benchmark_industry_match", BENCH_MATCH)):
        if key in given:
            if given[key] not in choices:
                raise SettingsError(f"{key} {given[key]!r} not valid: one of {list(choices)}")
            out[key] = given[key]
    return out


def effective_settings():
    """The approved settings, or (pending switch on only) FBX_NAICS_SETTINGS. Raises SettingsError when invalid."""
    return parse_settings(M.env_override("FBX_NAICS_SETTINGS"))


def label(cfg):
    return M.label(cfg == APPROVED_SETTINGS)


def excluded_name(name, cfg):
    """True when an industry row (NaicsDescription) is excluded under cfg["exclude"]."""
    n = "" if name is None else str(name)
    return ("N/A" in cfg["exclude"] and n == C.NA_SECTOR) or ("missing" in cfg["exclude"] and n.strip() == "")


def what_text(cfg):
    ex = cfg["exclude"]
    return ("N/A or missing NAICS" if len(ex) == 2 else "NAICS published as N/A" if ex == ["N/A"]
            else "missing NAICS description")


def settings_text(cfg):
    """The settings in plain words, shown with every provisional view."""
    ex = cfg["exclude"]
    parts = []
    if "N/A" in ex:
        parts.append('loans whose NAICS industry is published as "N/A" (no NAICS code)')
    if "missing" in ex:
        parts.append("loans with no NAICS description")
    t = "Industry analysis leaves out " + " and ".join(parts) + ". "
    t += ("Applies to: " + "; ".join(SCOPE_NAMES[s] for s in cfg["scope"]) + ". ") if cfg["scope"] else \
        "Applies to no industry view. "
    t += ("Industry shares and rankings are calculated over classified loans only. " if
          cfg["share_denominator"] == "classified" else
          "Industry shares are calculated over the whole portfolio, so the shown industries add up to less than "
          "100% (the excluded loans make up the rest). ")
    t += ("The prepayment SBA benchmark, the SBA benchmark triangles and the Benchmark tab industry comparison still "
          "include the N/A industry when the bank has N/A loans (rule C-8). "
          if cfg["benchmark_industry_match"] == "unchanged" else
          "SBA industry comparisons (prepayment SBA benchmark, SBA benchmark triangles and loan-age curves, Benchmark "
          "tab industry comparison) leave out the N/A industry. ")
    return t + ("Portfolio totals, vintages, headline measures, the All SBA 7(a) benchmark groups (the confirmed "
                "population, which still includes N/A), the Excel workbook, saved analyses and audit downloads are not "
                "changed.")


def money_short(v):
    a = abs(v or 0)
    if a >= 1e9:
        return f"${v / 1e9:,.2f}B"
    if a >= 1e6:
        return f"${v / 1e6:,.1f}M"
    if a >= 1e3:
        return f"${v / 1e3:,.0f}K"
    return f"${(v or 0):,.0f}"


def reconcile_text(excluded_loans, excluded_amt, total_loans, total_amt, cfg, extra=""):
    if not excluded_loans:
        return (f"Excluded from industry analysis: none (no loan has {what_text(cfg)}). Portfolio totals: "
                f"{total_loans:,} loans, {money_short(total_amt)}.")
    return (f"Excluded from industry analysis: {excluded_loans:,} loan{'' if excluded_loans == 1 else 's'}, "
            f"{money_short(excluded_amt)} ({what_text(cfg)}).{extra} Portfolio totals include them: "
            f"{total_loans:,} loans, {money_short(total_amt)}.")


def _sum(rows, keys):
    return {k: sum(r.get(k) or 0 for r in rows) for k in keys}


def _share(v, den):
    return v / den if den else "n/a"


# ---------------------------------------------------------------------------------------------------- views
def _industry_rows(block, cfg):
    """(classified rows with shares over the chosen denominator, reconciliation) for one bank block (full history)."""
    rows = block["industry"]
    keep = [r for r in rows if not excluded_name(r["name"], cfg)]
    gone = [r for r in rows if excluded_name(r["name"], cfg)]
    total = {k: block["total"].get(k) or 0 for k in ADDITIVE}
    classified, excluded = _sum(keep, ADDITIVE), _sum(gone, ADDITIVE)
    den = classified["orig"] if cfg["share_denominator"] == "classified" else total["orig"]
    out = [dict(r, share=_share(r["orig"], den)) for r in keep]
    rec = {"classified": classified, "excluded": excluded, "portfolio": total,
           "excluded_industries": [r["name"] for r in gone if r["loans"]], "share_denominator": cfg["share_denominator"],
           "excluded_share": _share(excluded["orig"], total["orig"]) if cfg["share_denominator"] == "total" else None,
           "text": reconcile_text(excluded["loans"], excluded["orig"], total["loans"], total["orig"], cfg)}
    return out, rec


def _activity(act, table_rows, table_rec, naics, cfg):
    """Lending Activity: industry-by-year cells and the concentration series without the excluded industries."""
    iy = act["industry_year"]
    keep = [r for r in iy["industries"] if not excluded_name(r["name"], cfg)]
    gone = [r for r in iy["industries"] if excluded_name(r["name"], cfg)]
    conc, by_year = [], []
    for c in act["concentration_by_year"]:
        y = str(c["year"])
        cells = [(r["name"], r["cells"][y]) for r in keep if y in r["cells"]]
        ex = [r["cells"][y] for r in gone if y in r["cells"]]
        cls_g = sum(v["gross"] for _, v in cells)
        ex_c = {k: sum(v[k] for v in ex) for k in LA_ADDITIVE}
        cls_c = {k: sum(v[k] for _, v in cells) for k in LA_ADDITIVE}
        den = cls_g if cfg["share_denominator"] == "classified" else cls_g + ex_c["gross"]
        gs = sorted((v["gross"] for _, v in cells), reverse=True)
        ranked = sorted(cells, key=lambda kv: (-kv[1]["gross"], kv[0]))[:5]
        conc.append({"year": c["year"], "industries": len(gs), "top1": gs[0] / den if den and gs else None,
                     "top5": sum(gs[:5]) / den if den else None, "gross": den,
                     "top": [{"name": s, "naics": naics.get(s, ""), "loans": v["loans"], "gross": v["gross"],
                              "share": v["gross"] / den if den else None} for s, v in ranked],
                     "excluded_loans": ex_c["loans"], "excluded_gross": ex_c["gross"]})
        by_year.append({"year": c["year"], "classified": cls_c, "excluded": ex_c})
    rec = dict(table_rec, by_year=by_year,
               industry_year={"classified": _sum(keep, LA_ADDITIVE), "excluded": _sum(gone, LA_ADDITIVE)})
    return dict(iy, industries=keep), conc, rec


def _prepayment(ppd, rows, as_of, cfg, release):
    """Prepayment industry table for the last complete year without the excluded industries; the excluded figures are
    those of the same engine's per-industry grids (prepayment.grid / add / rates)."""
    lg = PP.grid(rows, as_of, key=PP.by_industry)
    last = ppd["last_complete_year"]
    ex_keys = sorted(k for k in lg if excluded_name(k, cfg))
    cls_keys = sorted(k for k in lg if not excluded_name(k, cfg))

    def at(keys):
        g = PP.add(lg, keys)
        r = {x["year"]: x for x in PP.rates(g, as_of)["rows"]}.get(last) or {}
        return dict({k: r.get(k) or 0 for k in PP_ADDITIVE}, loans=g["loans"],
                    gross=sum(g["orig"].values()) + g["dx_disbursed_after_amt"])
    lender = {x["year"]: x for x in ppd["lender"]["rows"]}.get(last) or {}
    portfolio = dict({k: lender.get(k) or 0 for k in PP_ADDITIVE}, loans=len(rows),
                     gross=sum(float(r[C.F_BALANCE] or 0) for r in rows))
    exc, cls = at(ex_keys), at(cls_keys)
    extra = (f" Their estimated opening balance in {last}: {money_short(exc['opening'])}." if exc["opening"] else "")
    rec = {"year": last, "classified": cls, "excluded": exc, "portfolio": portfolio, "excluded_industries": ex_keys,
           "text": reconcile_text(exc["loans"], exc["gross"], portfolio["loans"], portfolio["gross"], cfg, extra)}
    out = dict(ppd, industries=[r for r in ppd["industries"] if not excluded_name(r["name"], cfg)])
    if cfg["benchmark_industry_match"] == "exclude_na" and ppd.get("benchmark") and release is not None:
        inds = [k for k in sorted(lg) if not excluded_name(k, cfg)]
        bg = PP.add(release["industries"], inds)
        first = ppd["first_year"]
        out["benchmark"] = dict(ppd["benchmark"], rows=PP._rows(PP.rates(bg, as_of), first), checks=PP._checks(bg),
                                loans=bg["loans"], industries=len(inds),
                                industries_missing=[k for k in inds if k not in release["industries"]],
                                population="All eligible SBA 7(a) loans in the lender's industries other than N/A")
        bcum = {c["vintage"]: c for c in PP.cumulative(bg)}
        out["cumulative"] = [dict(c, bench_cum_pif=bcum[c["vintage"]]["cum_pif"] if c["vintage"] in bcum else None,
                                  bench_orig=bcum[c["vintage"]]["orig"] if c["vintage"] in bcum else None)
                             for c in ppd["cumulative"]]
        rec["benchmark"] = {"industries_before": ppd["benchmark"]["industries"], "industries_after": len(inds),
                            "loans_before": ppd["benchmark"]["loans"], "loans_after": bg["loans"]}
    return out, rec


INSIGHT_LABEL = "Industry analysis"


def _insights(ins, bank, cfg):
    """Executive Portfolio: the industry observation recomputed over classified rows, plus the reconciling line."""
    from . import insights as IN
    out = copy.deepcopy(ins)
    recs = {}
    for g, grp in out["groups"].items():
        if g not in bank["full"]:
            continue
        rows, rec = _industry_rows(bank["full"][g], cfg)
        recs[g] = rec
        lines = [ln for ln in grp["lines"] if ln.get("kind") != "industry"]
        at = next((i for i, ln in enumerate(grp["lines"]) if ln.get("kind") == "industry"), None)
        if at is None:
            continue                       # no industry observation in the confirmed text (one industry or none)
        inds = sorted((r for r in rows if r["loans"]), key=lambda r: -r["orig"])
        new = []
        if len(inds) > 1:
            top = inds[0]
            top5 = sum(r["share"] for r in inds[:5]) if len(inds) >= 5 else None
            base = " of classified loans" if cfg["share_denominator"] == "classified" else ""
            new.append({"kind": "industry", "label": "Industry exposure", "text":
                        f"Largest industry {IN.industry_name(top['name'])}, {IN.pct(top['share'])} of original gross "
                        f"amount{base}" + (f"; largest five industries {IN.pct(top5)}" if top5 is not None else "")
                        + f"; {IN.plural(len(inds), 'industry')} with loans."})
        new.append({"kind": "limit", "label": INSIGHT_LABEL, "text": f"{label(cfg)}. {rec['text']}"})
        grp["lines"] = lines[:at] + new + lines[at:]
    return out, recs


def build(payload, rows, as_of, cfg=None, release=None):
    """The dashboard display copy: payload unchanged except copies of the scoped industry sections, plus PAYLOAD_KEY.
    rows = the analysis population (the lender's eligible rows within the horizon), used for the prepayment table's
    per-industry grids and for the loan-level NAICS check only."""
    cfg = cfg or effective_settings()
    out = dict(payload)
    bank = payload["bank"]
    naics = {r["name"]: r.get("naics", "") for r in bank["full"]["total"]["industry"]}
    ind_rows, ind_rec = _industry_rows(bank["full"]["total"], cfg)
    views = {}
    if "industries_tab" in cfg["scope"]:
        views["industries_tab"] = {"rows": ind_rows, "reconcile": ind_rec,
                                   "industry_chart": sum(1 for r in ind_rows if r["loans"]) >= 2}
    act = payload.get("activity") or {}
    if "lending_activity" in cfg["scope"] and act.get("industry_year"):
        iy, conc, rec = _activity(act, ind_rows, ind_rec, naics, cfg)
        out["activity"] = dict(act, industry_year=iy, concentration_by_year=conc)
        views["lending_activity"] = {"table_rows": ind_rows, "reconcile": rec}
    ppd = payload.get("prepayment") or {}
    if ppd.get("available") and ("prepayment_industry" in cfg["scope"] or
                                 cfg["benchmark_industry_match"] == "exclude_na"):
        pp_out, rec = _prepayment(ppd, rows, as_of, cfg, release)
        if "prepayment_industry" not in cfg["scope"]:
            pp_out["industries"] = ppd["industries"]
        out["prepayment"] = pp_out
        if "prepayment_industry" in cfg["scope"]:
            views["prepayment_industry"] = {"reconcile": rec}
        if "benchmark" in rec:
            views["prepayment_benchmark"] = rec["benchmark"]
    if cfg["benchmark_industry_match"] == "exclude_na" and payload.get("industry_comparison"):
        ic = payload["industry_comparison"]
        out["industry_comparison"] = {g: [r for r in rows if not excluded_name(r["name"], cfg)] for g, rows in ic.items()}
        views["benchmark_industry_comparison"] = {g: [r["name"] for r in rows if excluded_name(r["name"], cfg)]
                                                  for g, rows in ic.items()}
    if "insights" in cfg["scope"] and payload.get("insights"):
        out["insights"], recs = _insights(payload["insights"], bank, cfg)
        views["insights"] = {"reconcile": recs}
    # loan-level check of the definition: a blank NaicsCode under a named industry would not be excluded
    blank_named = sum(1 for r in rows if not (r.get("NaicsCode") or "").strip()
                      and not excluded_name(r.get(C.F_SECTOR), cfg))
    out[PAYLOAD_KEY] = {"version": VERSION, "label": label(cfg), "approved": cfg == APPROVED_SETTINGS,
                        "settings": copy.deepcopy(cfg), "benchmark_note": M.BENCHMARK_NA_NOTE,
                        "settings_text": settings_text(cfg), "excluded_what": what_text(cfg), "views": views,
                        "blank_code_in_named_industry": blank_named}
    return out


# Inventory of every industry view and industry-matched SBA calculation (owner requirement, 8 December 2026), with the
# approved methodology on and the approved settings. (view, "excludes" / "includes" N/A and missing NAICS, deciding code
# path). tests/test_methodology_release.py asserts each entry against live and saved payloads.
INVENTORY = (
    ("Portfolio Analysis > Industries: bank rows, % of Total Orig. (classified), SBA columns per industry", "excludes",
     "naics_exclusion.build -> views.industries_tab (dashboard swaps B.full.total.industry)"),
    ("Lending Activity: industry tables, five largest industries, concentration chart", "excludes",
     "naics_exclusion.build -> _activity"),
    ("Executive Portfolio: industry observation", "excludes", "naics_exclusion.build -> _insights"),
    ("Prepayments: By industry, page's year (last complete year)", "excludes", "naics_exclusion.build -> _prepayment"),
    ("Prepayments: By industry, any other year (live year-selector endpoint)", "excludes",
     "app.dashboard_prepayment_industries -> naics_exclusion.industry_year_view"),
    ("Prepayments: SBA benchmark annual rates and SBA cumulative prepayment by vintage", "excludes",
     "naics_exclusion.build -> _prepayment (benchmark_industry_match exclude_na; prepayment.add over the release grid)"),
    ("Benchmark tab: industry comparison table (bank vs SBA, per industry)", "excludes",
     "naics_exclusion.build (benchmark_industry_match exclude_na)"),
    ("SBA static pool (Stream C): SBA triangles and SBA loan-age curves", "excludes",
     "analysis.compute -> naics_exclusion.benchmark_industries -> analysis.benchmark_static_pool"),
    ("All SBA 7(a) industry-matched benchmark groups (All loans, Standard, Small, Non-CRE, CRE): Benchmark tab, "
     "Executive scorecard tiles, Vintages SBA column", "includes",
     "analysis._compute -> bench_data / benchmark.tables (confirmed population, reproduced by the Excel workbook); "
     "the page says so (BENCHMARK_NA_NOTE)"),
    ("Bank CRE / Non-CRE groups (Stream D)", "includes",
     "analysis._extend_cre (bank portfolio groups over all industries, compared with the confirmed SBA groups); "
     "the page says so"),
    ("Compare Lenders: benchmark columns and credit charts", "includes",
     "compare.column from analysis.compute's confirmed benchmark; the page says so"),
    ("Excel workbook", "includes", "bank_workbook_generator (unchanged)"),
    ("Audit downloads", "includes", "app._audit_response <- analysis.compute(provisional=False)"),
    ("Saved analyses: dashboard, saved year endpoint, Executive / Evidence / Claims / Benchmark Intelligence views",
     "includes", "frozen payload (saved.save stores analysis.compute(provisional=False)); the saved page says so"),
)


def benchmark_industries(names, cfg=None):
    """The industries of an industry-matched SBA comparison on a live dashboard: the lender's industries, without the
    excluded ones when the approved methodology is on and benchmark_industry_match is "exclude_na"."""
    if not M.approved():
        return list(names)
    cfg = cfg or effective_settings()
    if cfg["benchmark_industry_match"] != "exclude_na":
        return list(names)
    return [n for n in names if not excluded_name(n, cfg)]


def industry_year_view(res, cfg=None):
    """The Prepayments By-industry table of one selected year (prepayment.industry_year) on a live dashboard: the
    same rows as the page's default year after the exclusion (approved methodology on), plus the reconciling line."""
    if not M.approved():
        return res
    cfg = cfg or effective_settings()
    if "prepayment_industry" not in cfg["scope"]:
        return res
    gone = [r for r in res["industries"] if excluded_name(r["name"], cfg)]
    keep = [r for r in res["industries"] if not excluded_name(r["name"], cfg)]
    y = res["year"]
    text = (f"Excluded from industry analysis in {y}: {', '.join('N/A (no NAICS code)' if r['name'] == C.NA_SECTOR else (r['name'] or 'missing NAICS') for r in gone)}, "
            f"estimated opening balance {money_short(sum(r['opening'] for r in gone))}; portfolio totals include it."
            if gone else f"Excluded from industry analysis in {y}: none (no {what_text(cfg)} with an opening balance).")
    return dict(res, industries=keep, naics_exclusion={"label": label(cfg), "excluded_industries": [r["name"] for r in gone],
                                                       "excluded_opening": sum(r["opening"] for r in gone), "text": text})


# What build() replaces in a payload, per analysis (bounded): a repeated dashboard request re-applies it without reading
# the lender's loan rows again (the web process keeps one lender's rows, settings.BANK_CACHE). Holds only the replaced
# sections, never a copy of the payload.
_display_cache = OrderedDict()
_display_lock = threading.Lock()
DISPLAY_CACHE = 8
DISPLAY_KEYS = ("activity", "prepayment", "insights", "industry_comparison", PAYLOAD_KEY)


def display_payload(period, sel, payload, h):
    """/dashboard only, approved methodology on: the display copy for a computed (non-empty) payload. Never saved."""
    if not M.approved() or payload.get("empty") or "bank" not in payload:
        return payload
    cfg = effective_settings()
    c = payload["criteria"]
    key = (period, sel["bank_name"], sel["bank_state"], sel["cert"], tuple(sel["location_ids"]), c["threshold"],
           HZ.key(h), json.dumps(cfg, sort_keys=True), json.dumps(payload.get("provisional_cre"), default=str))
    with _display_lock:
        delta = _display_cache.get(key)
        if delta is not None:
            _display_cache.move_to_end(key)
    if delta is None:
        from . import analysis as AN
        ext, _ = AN.bank_data(period, sel)
        rows, _ = HZ.select_disclosed(ext["rows"], h)
        from datetime import date
        as_of = date.fromisoformat(c["as_of"])
        release = None
        if cfg["benchmark_industry_match"] == "exclude_na" and (payload.get("prepayment") or {}).get("benchmark"):
            release = PP.release_grid(GB.periods()[period], progress=lambda *_: None)
        out = build(payload, rows, as_of, cfg, release)
        delta = {k: out[k] for k in DISPLAY_KEYS if k in out and out[k] is not payload.get(k)}
        with _display_lock:
            _display_cache[key] = delta
            while len(_display_cache) > DISPLAY_CACHE:
                _display_cache.popitem(last=False)
    return dict(payload, **delta)
