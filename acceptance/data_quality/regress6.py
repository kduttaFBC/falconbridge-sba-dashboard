"""Step 6 regression: the analysis horizon in the Excel workbook.

  python acceptance/data_quality/regress6.py --horizon w_wb_hz --payloads w_hz   # horizon workbooks vs oracle and dashboard
  python acceptance/data_quality/regress6.py --full w_wb_full                     # Full-history workbooks vs Step 3

Horizon workbooks (values recalculated by LibreOffice, i.e. the template's own formulas on the horizon population):
  oracle     Threshold_Analysis TOTAL row of all six blocks and PerformanceSummary K6:W6 (bank), PerformanceSummary
             row 6 of All / Standard / Small (benchmark), Analysis_Horizon (window, population, H1, undisbursed, D4
             industries, vintage coverage) and the FOIA rows themselves (multiset) against oracle_horizon.py, which
             imports nothing from the application;
  dashboard  EVERY Threshold_Analysis value cell (total, vintage, Date exceptions, industry, subprogram rows; six
             blocks), the PerformanceSummary bank vintage rows (K:W) and benchmark rows (row 6, vintages, Date
             exceptions, sectors; three groups), charge-offs by year, Analysis_Horizon and the data-quality scopes
             against the dashboard payload captured for the same lender, release, threshold and horizon;
  checks     every Validation / Threshold_Analysis check PASS, PASS + FAIL = checks; the job's own checks all PASS;
  refusals   a refused workbook must be an empty window in the oracle (no loan approved in it), never anything else.
Full history: formulas identical on every sheet except Generation_Info; recalculated values identical except the
declared cells; check outcomes identical; FOIA helper formulas identical.
"""
import argparse
import gzip
import json
import math
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
R = HERE / "runs"
NA = object()
TA_MEASURES = ("loans", "orig", "guar", "unguar", "avg", "active", "active_orig", "age", "chgoff", "chgoff_orig",
               "chgoff_amt", "pif_orig", "purch_orig", "cum_def", "severity", "cum_loss", "pif_pct", "purch_pct")
TA_BLOCKS = [("full", "total"), ("full", "above"), ("full", "below"), ("fy2000", "total"), ("fy2000", "above"),
             ("fy2000", "below")]
ORACLE_KEYS = ("loans", "orig", "avg", "active", "active_orig", "age", "chgoff", "chgoff_orig", "chgoff_amt",
               "pif_orig", "cum_def", "severity", "cum_loss", "purch_pct")
PS_BANK = {"K": "loans", "L": "active", "M": "orig", "O": "avg", "P": "active_orig", "Q": "age", "R": "chgoff",
           "S": "cum_def", "T": "severity", "U": "cum_loss", "W": "purch_pct"}
BENCH_GROUPS = {"X": "total", "AJ": "above", "AV": "below"}
BENCH_OFF = {"loans": 0, "orig": 1, "avg": 3, "active": 4, "active_orig": 5, "chgoff": 6, "cum_def": 7, "severity": 8,
             "cum_loss": 9, "purch_pct": 11}
ORACLE_BENCH = ("loans", "orig", "chgoff", "cum_def", "severity", "cum_loss")


def load(p):
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return json.load(f)


def col(letter):
    n = 0
    for ch in letter:
        n = n * 26 + ord(ch) - 64
    return n


def letter(n):
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def norm(v):
    if v is None or v == "" or v == "n/a" or v == "<missing>":
        return NA
    return v


def same(a, b):
    a, b = norm(a), norm(b)
    if a is NA or b is NA:
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-6)
    return a == b


class Rep:
    def __init__(self):
        self.n, self.diff = {}, []

        self.declared = {}

    def cmp(self, kind, tag, where, wb, ref, denom=None, nof=False, blank_if=None):
        """denom = the dashboard row's denominator (original amount). An empty row (denominator 0) is shown n/a on the
        dashboard and 0 or "na" by the template's own ratio formulas (existing convention, Full history alike): that,
        and only that, is counted as a declared display difference."""
        self.n[kind] = self.n.get(kind, 0) + 1
        if same(wb, ref):
            return
        if wb is None and blank_if and norm(ref) == 0:            # template =IF(U<r>=0,"",U<r>/S<r>): blank, not 0
            k = f"{kind}: template ratio left blank when its numerator is 0 (existing template; same in Full history)"
            self.declared[k] = self.declared.get(k, 0) + 1
            return
        if wb is None and nof:
            k = f"{kind}: template cell without a formula (existing template; same in Full history)"
            self.declared[k] = self.declared.get(k, 0) + 1
            return
        if denom == 0 and norm(ref) is NA and wb in (0, "na", "n/a"):
            k = f"{kind}: empty row shown {wb!r} by the template, n/a on the dashboard (denominator 0)"
            self.declared[k] = self.declared.get(k, 0) + 1
            return
        self.diff.append({"kind": kind, "tag": tag, "where": where, "workbook": wb, "reference": ref})


def rows_of(vals, sheet):
    out = {}
    for k, v in vals.get(sheet, {}).items():
        m = re.match(r"([A-Z]+)(\d+)$", k)
        out.setdefault(int(m.group(2)), {})[m.group(1)] = v
    return out


def ta_sections(vals):
    """Threshold_Analysis rows: {(kind, key): row} for total / vintage / industry / subprogram, and the charge-off rows."""
    rows = rows_of(vals, "Threshold_Analysis")
    out, kind, co = {}, None, {}
    for r in sorted(rows):
        if r < 10:
            continue
        a, b = rows[r].get("A"), rows[r].get("B")
        if isinstance(a, str) and a.startswith("Charge-offs by year"):
            start = r
            break
        if a == "TOTAL":
            out[("total", "TOTAL")] = r
        elif a is None and isinstance(b, str):
            kind = {"Vintage": "v", "Industry": "i", "Subprogram": "s"}.get(b.split(" ")[0], kind)
        elif a is not None:
            out[(kind, a)] = r
    else:
        start = None
    if start:
        for r in sorted(x for x in rows if x > start + 1):
            a = rows[r].get("A")
            if isinstance(a, (int, float)):
                co[int(a)] = r
            elif a is None or (isinstance(a, str) and a.startswith("Loan status")):
                if co:
                    break
    return rows, out, co


def ps_rows(vals):
    rows = rows_of(vals, "PerformanceSummary")
    yr, sec, dx, in_sec = {}, {}, None, False
    for r in sorted(rows):
        a, b = rows[r].get("A"), rows[r].get("B")
        if isinstance(b, str) and b.startswith("TOTAL by Industry"):
            in_sec = True
            continue
        if in_sec and a is not None:
            sec[a] = r
        elif isinstance(a, (int, float)) and 1900 < a < 2100 and r > 20:
            yr[int(a)] = r
        elif a == "Date exceptions":
            dx = r
    return rows, yr, sec, dx


def payload_lists(pay, prefix, keyname):
    """{key: index} of a flattened payload list, e.g. bank.full.total.vintage[i].year."""
    out = {}
    pat = re.compile(re.escape(prefix) + r"\[([^\]]+)\]\." + keyname + "$")
    for k, v in pay.items():
        m = pat.match(k)
        if m:
            out[v] = m.group(1)                        # the flattened list token, e.g. "year=1991" or "3"
    return out


def cmp_dashboard(rep, tag, vals, pay, formulas=None):
    psf = (formulas or {}).get("PerformanceSummary", {})
    rows, ta, co = ta_sections(vals)
    for bi, (h, g) in enumerate(TA_BLOCKS):
        base = f"bank.{h}.{g}"
        vix, iix, six = (payload_lists(pay, f"{base}.vintage", "year"), payload_lists(pay, f"{base}.industry", "name"),
                         payload_lists(pay, f"{base}.subprogram", "name"))
        for (kind, key), r in ta.items():
            if kind == "total":
                p = f"{base}.total"
            elif kind == "v" and key == "Date exceptions":
                p = f"{base}.date_exceptions"
            elif kind == "v":
                p = f"{base}.vintage[{vix[key]}]" if key in vix else None
            elif kind == "i":
                p = f"{base}.industry[{iix[key]}]" if key in iix else None
            else:
                p = f"{base}.subprogram[{six[key]}]" if key in six else None
            if p is None:
                rep.diff.append({"kind": "dashboard: row missing in payload", "tag": tag, "where": f"TA {kind} {key}"})
                continue
            for mi, m in enumerate(TA_MEASURES):
                pk = f"{p}.{m}"
                if pk in pay:
                    rep.cmp("dashboard: Threshold_Analysis cell", tag, f"{letter(3 + 18 * bi + mi)}{r} {pk}",
                            rows[r].get(letter(3 + 18 * bi + mi)), pay[pk])
    for j, g in enumerate(("total", "above", "below")):                  # charge-offs by year
        yix = payload_lists(pay, f"chgoff_by_year.{g}.years", "year")
        for y, r in co.items():
            if y in yix:
                rep.cmp("dashboard: charge-offs by year", tag, f"TA row {r} {g} {y} loans", rows[r].get(letter(3 + 2 * j)),
                        pay[f"chgoff_by_year.{g}.years[{yix[y]}].loans"])
                rep.cmp("dashboard: charge-offs by year", tag, f"TA row {r} {g} {y} amount", rows[r].get(letter(4 + 2 * j)),
                        pay[f"chgoff_by_year.{g}.years[{yix[y]}].amount"])
    prow, yr, sec, dx = ps_rows(vals)
    vix = payload_lists(pay, "bank.full.total.vintage", "year")
    for c, m in PS_BANK.items():                                          # template formulas K:W
        rep.cmp("dashboard: PerformanceSummary bank", tag, f"{c}6", prow[6].get(c), pay[f"bank.full.total.total.{m}"])
        for y, r in yr.items():
            if y in vix:
                q = f"bank.full.total.vintage[{vix[y]}]"
                rep.cmp("dashboard: PerformanceSummary bank", tag, f"{c}{r}", prow[r].get(c), pay[f"{q}.{m}"],
                        denom=pay.get(f"{q}.orig"), nof=f"{c}{r}" not in psf,
                        blank_if=re.match(rf'=IF\((?P<n>[A-Z]+){r}=0,"",(?P=n){r}/', psf.get(f"{c}{r}") or ""))
        if dx:
            rep.cmp("dashboard: PerformanceSummary bank", tag, f"{c}{dx}", prow[dx].get(c),
                    pay[f"bank.full.total.date_exceptions.{m}"], denom=pay.get("bank.full.total.date_exceptions.orig"))
    for c0, g in BENCH_GROUPS.items():                                    # template formulas X:CE
        base = f"benchmark.{g}"
        bvix, bsix = payload_lists(pay, f"{base}.vintage", "year"), payload_lists(pay, f"{base}.sector", "name")
        for m, off in BENCH_OFF.items():
            c = letter(col(c0) + off)
            rep.cmp("dashboard: PerformanceSummary benchmark", tag, f"{c}6", prow[6].get(c), pay[f"{base}.total.{m}"])
            for y, r in yr.items():
                if y in bvix:
                    q = f"{base}.vintage[{bvix[y]}]"
                    rep.cmp("dashboard: PerformanceSummary benchmark", tag, f"{c}{r}", prow[r].get(c), pay[f"{q}.{m}"],
                            denom=pay.get(f"{q}.orig"))
            if dx:
                rep.cmp("dashboard: PerformanceSummary benchmark", tag, f"{c}{dx}", prow[dx].get(c),
                        pay[f"{base}.date_exceptions.{m}"], denom=pay.get(f"{base}.date_exceptions.orig"))
            for s, r in sec.items():
                if s in bsix:
                    q = f"{base}.sector[{bsix[s]}]"
                    rep.cmp("dashboard: PerformanceSummary benchmark", tag, f"{c}{r}", prow[r].get(c), pay[f"{q}.{m}"],
                            denom=pay.get(f"{q}.orig"))
    if not pay.get("criteria.horizon.filter"):           # Full history (Step 7 saved analyses): no horizon sheet
        rep.cmp("dashboard: Full history has no Analysis_Horizon sheet", tag, "sheet", "Analysis_Horizon" in vals, False)
        cix, ah = {}, None
    else:
        ah = vals.get("Analysis_Horizon", {})
    for cell, pk in () if ah is None else (("B12", "identity.eligible"), ("B13", "identity.in_horizon"),
                     ("B15", "horizon_disclosure.excluded.lender.loans"), ("C15", "horizon_disclosure.excluded.lender.orig"),
                     ("B18", "horizon_disclosure.undisbursed.loans"), ("C18", "horizon_disclosure.undisbursed.orig"),
                     ("B21", "benchmark_population.loans"), ("C21", "benchmark_population.orig"),
                     ("B22", "horizon_disclosure.excluded.benchmark.loans"),
                     ("B23", "horizon_disclosure.benchmark.industries_in_horizon"),
                     ("B6", "criteria.horizon.start"), ("B7", "criteria.horizon.end"), ("B8", "criteria.horizon.as_of"),
                     ("B5", "criteria.horizon.kind"), ("B4", "criteria.horizon.label")):
        v = ah.get(cell)
        rep.cmp("dashboard: Analysis_Horizon", tag, cell, v[:10] if cell in ("B6", "B7", "B8") and v else v, pay.get(pk))
    cix = payload_lists(pay, "horizon_disclosure.coverage.vintages", "vintage") if ah is not None else {}
    arows = rows_of(vals, "Analysis_Horizon")
    seen = 0
    for r in sorted(x for x in arows if x >= 28):
        a = arows[r].get("A")
        if a in (None, "Total", "Rules"):
            break
        seen += 1
        i = cix.get(a)
        for cl, m in (("B", "in_horizon"), ("C", "all"), ("D", "coverage"), ("E", "in_horizon_orig"), ("F", "all_orig")):
            rep.cmp("dashboard: vintage coverage", tag, f"{cl}{r} {a}", arows[r].get(cl),
                    pay.get(f"horizon_disclosure.coverage.vintages[{i}].{m}") if i is not None else "<missing>")
    if ah is not None:
        rep.cmp("dashboard: vintage coverage", tag, "number of vintages", seen, len(cix))
    dq = rows_of(vals, "Data_Quality_Exceptions")
    for r, rr in dq.items():
        k = {"Release-wide": "release", "This lender": "lender", "Selected analysis population": "selected"}.get(rr.get("A"))
        if k and isinstance(rr.get("C"), (int, float)):
            for cl, m in (("B", "label"), ("C", "eligible"), ("D", "flags"), ("E", "unique_loans"), ("F", "unique_orig")):
                rep.cmp("dashboard: data-quality scopes", tag, f"{cl}{r} {k}", rr.get(cl),
                        pay.get(f"data_quality.scopes.{k}.{m}"))


def cmp_oracle(rep, tag, vals, o, window, foia, orc_rows):
    rows, ta, _ = ta_sections(vals)
    r = ta[("total", "TOTAL")]
    for bi, (h, g) in enumerate(TA_BLOCKS):
        for m in ORACLE_KEYS:
            rep.cmp("oracle: Threshold_Analysis totals", tag, f"{h}.{g}.{m}",
                    rows[r].get(letter(3 + 18 * bi + TA_MEASURES.index(m))), o["blocks"][f"{h}.{g}"][m])
    prow = rows_of(vals, "PerformanceSummary")
    for c, m in PS_BANK.items():
        rep.cmp("oracle: PerformanceSummary bank row 6", tag, f"{c}6 {m}", prow[6].get(c), o["blocks"]["full.total"][m])
    for c0, g in BENCH_GROUPS.items():
        for m in ORACLE_BENCH:
            rep.cmp("oracle: PerformanceSummary benchmark row 6", tag, f"{c0}+{BENCH_OFF[m]} {g}.{m}",
                    prow[6].get(letter(col(c0) + BENCH_OFF[m])), o["benchmark"][g][m])
    ah = vals.get("Analysis_Horizon", {})
    for cell, ref in (("B6", window[0]), ("B7", window[1]), ("B13", o["in_horizon"]), ("B15", o["excluded"]),
                      ("B18", o["undisbursed"][0]), ("C18", o["undisbursed"][1]), ("B23", o["industries"])):
        v = ah.get(cell)
        rep.cmp("oracle: Analysis_Horizon", tag, cell, v[:10] if cell in ("B6", "B7") and v else v, ref)
    arows = rows_of(vals, "Analysis_Horizon")
    got = {}
    for rr in sorted(x for x in arows if x >= 28):
        a = arows[rr].get("A")
        if a in (None, "Total", "Rules"):
            break
        got[str(a)] = [arows[rr].get("B"), arows[rr].get("C")]
    rep.cmp("oracle: vintage coverage", tag, "all vintages", json.dumps(got, sort_keys=True),
            json.dumps(o["coverage"], sort_keys=True))
    rep.cmp("oracle: FOIA membership", tag, "FOIA rows (multiset)", foia == orc_rows,  True)
    if foia != orc_rows:
        rep.diff[-1].update(workbook=len(foia), reference=len(orc_rows))


def horizon(run, payrun):
    rep = Rep()
    idx = json.loads((R / run / "index.json").read_text())["workbooks"]
    orc = {rel: load(HERE / "oracle_horizon" / f"{rel}.json.gz") for rel in ("20260630", "20260930")}
    status = {"generated": 0, "refused_empty_window": 0, "refused_other": [], "error": [], "recalc_timeout": [],
              "check_outcomes": {}, "job_checks_failed": [], "validation_summaries_not_reconciled": []}
    for tag, rec in sorted(idx.items()):
        rel, rest = tag.split("_", 1)
        m = re.match(r"(.+)_(\d+)_(5y|10y|20y|fy2000|custom_2006_2012|boundary_day|pre_fy2000)$", rest)
        if not m:                                          # Full history (Step 7 saved analyses): dashboard only
            if rec["status"] != "generated" or not rec.get("recalc_file"):
                status["error"].append({"tag": tag, "message": rec.get("message") or "not recalculated"})
                continue
            status["generated"] += 1
            if not all(ok for _, ok, _ in rec["job_checks"]):
                status["job_checks_failed"].append(tag)
            rep.cmp("job: horizon recorded", tag, "Full history", rec["horizon"]["filter"], False)
            for k, v in rec["check_outcomes"].items():
                status["check_outcomes"][k] = status["check_outcomes"].get(k, 0) + v
            ext = load(R / run / "workbook_extract" / f"{tag}.json.gz")
            cmp_dashboard(rep, tag, ext["values"], load(R / payrun / "payloads" / f"{tag}.json.gz"), ext["formulas"])
            continue
        slug, t, wk = m.groups()
        o = orc[rel]["lenders"][f"{slug}_{t}_{wk}"]
        window = orc[rel]["windows"][wk]
        if rec["status"] == "refused":
            if o["in_horizon"] == 0 and "no eligible loan" in rec["message"]:
                status["refused_empty_window"] += 1
            else:
                status["refused_other"].append({"tag": tag, "message": rec["message"]})
            continue
        if rec["status"] != "generated":
            status["error"].append({"tag": tag, "message": rec.get("message")})
            continue
        status["generated"] += 1
        if o["in_horizon"] == 0:
            status["refused_other"].append({"tag": tag, "message": "generated for an empty window"})
        if not all(ok for _, ok, _ in rec["job_checks"]):
            status["job_checks_failed"].append(tag)
        hz = rec["horizon"]
        rep.cmp("job: horizon recorded", tag, "window", [hz["start"], hz["end"]], window)
        foia = load(R / run / "foia_rows" / f"{tag}.json.gz")
        orows = orc[rel]["rows"][f"{slug}_{wk}"]
        if not rec.get("recalc_file"):
            status["recalc_timeout"].append({"tag": tag, "seconds": rec.get("recalc_seconds"), "loans": o["in_horizon"]})
            rep.cmp("oracle: FOIA membership", tag, "FOIA rows (multiset)", foia == orows, True)
            continue
        for k, v in rec["check_outcomes"].items():
            status["check_outcomes"][k] = status["check_outcomes"].get(k, 0) + v
        for sh, s in rec["reported_summary"].items():
            n, p_, f_ = s.get("B3", s.get("B5")), s.get("D3", s.get("D5")), s.get("F3", s.get("F5"))
            if None in (n, p_, f_) or p_ + f_ != n or f_:
                status["validation_summaries_not_reconciled"].append({"tag": tag, "sheet": sh, "summary": s})
        ext = load(R / run / "workbook_extract" / f"{tag}.json.gz")
        vals = ext["values"]
        cmp_oracle(rep, tag, vals, o, window, foia, orows)
        pp = R / payrun / "payloads" / f"{tag}.json.gz"
        if pp.exists():
            cmp_dashboard(rep, tag, vals, load(pp), ext["formulas"])
        else:
            rep.diff.append({"kind": "dashboard payload missing", "tag": tag})
    return {"status": status, "compared": rep.n, "declared_display": rep.declared, "differences": rep.diff[:500],
            "n_differences": len(rep.diff)}


# ------------------------------------------------------------------ Full history vs Step 3
GI_DECLARED = {"Generated (local time)", "Generator version", "Workbook layout", "Validation methodology",
               "Selection entered by analyst"}
GI_NEW = ("Analysis horizon",)


def step3_extract(tag):
    for lab in ("t0", "t1", "t2", "t3", "t4"):
        p = R / lab / "workbook_extract" / f"{tag}.json.gz"
        if p.exists():
            return lab, load(p)
    return None, None


def full(run):
    out = {"workbooks": {}, "formula_differences": 0, "value_differences": 0, "outcome_differences": 0,
           "declared": {}, "unexplained": []}
    idx = json.loads((R / run / "index.json").read_text())["workbooks"]
    for tag, rec in sorted(idx.items()):
        lab, A = step3_extract(tag)
        w = {"status": rec["status"], "step3_run": lab}
        if rec["status"] != "generated":
            w["message"] = rec.get("message")
            out["unexplained"].append({"tag": tag, "what": "not generated", "message": rec.get("message")})
            out["workbooks"][tag] = w
            continue
        B_ = load(R / run / "workbook_extract" / f"{tag}.json.gz")
        if A is None:                                           # Wells Fargo: Step 3 workbook preserved, formulas only
            import capture as CP
            wf = HERE / "checkpoints" / "step3" / "evidence" / "wellsfargo"
            src = next(wf.glob("step3_*.xlsx"), None) if wf.exists() else None
            A = CP.extract_workbook(src, None) if src else None
            w["step3_run"] = "checkpoint step3 (formulas only)" if A else None
        if A is None:
            out["unexplained"].append({"tag": tag, "what": "no Step 3 reference"})
            out["workbooks"][tag] = w
            continue
        fd = []
        for sh in set(A["formulas"]) | set(B_["formulas"]):
            if sh == "Generation_Info":
                continue
            fa, fb = A["formulas"].get(sh, {}), B_["formulas"].get(sh, {})
            for c in set(fa) | set(fb):
                if fa.get(c) != fb.get(c):
                    fd.append(f"{sh}!{c}")
        if A["foia_patterns"] != B_["foia_patterns"]:
            fd.append("FOIA helper formula patterns")
        w["formula_differences"] = fd[:50]
        out["formula_differences"] += len(fd)
        vd = []
        if A.get("values") and B_.get("values"):
            for sh in set(A["values"]) | set(B_["values"]):
                va, vb = A["values"].get(sh, {}), B_["values"].get(sh, {})
                if sh == "Generation_Info":
                    ga = {va[k]: va.get("B" + k[1:]) for k in va if k.startswith("A")}
                    gb = {vb[k]: vb.get("B" + k[1:]) for k in vb if k.startswith("A")}
                    for k in set(ga) | set(gb):
                        if ga.get(k) == gb.get(k):
                            continue
                        if k in GI_DECLARED or (k not in ga and str(k).startswith(GI_NEW)):
                            out["declared"][f"Generation_Info: {k}"] = out["declared"].get(f"Generation_Info: {k}", 0) + 1
                        else:
                            vd.append(f"Generation_Info: {k}: {ga.get(k)!r} -> {gb.get(k)!r}")
                    continue
                for c in set(va) | set(vb):
                    if same(va.get(c), vb.get(c)):
                        continue
                    if sh == "Data_Quality_Exceptions" and vb.get("A" + re.sub(r"\D", "", c)) == "Selected analysis population" \
                            and c.startswith("B"):
                        out["declared"]["Data_Quality_Exceptions: selected-scope label (names the full approval range)"] = \
                            out["declared"].get("Data_Quality_Exceptions: selected-scope label (names the full approval range)", 0) + 1
                        continue
                    vd.append(f"{sh}!{c}: {va.get(c)!r} -> {vb.get(c)!r}")
            oa = {k: v["outcome"] for k, v in A["checks"].items()}
            ob = {k: v["outcome"] for k, v in B_["checks"].items()}
            od = [k for k in set(oa) | set(ob) if oa.get(k) != ob.get(k)]
            w["outcome_differences"] = od[:50]
            out["outcome_differences"] += len(od)
            w["checks"] = rec.get("check_outcomes")
        else:
            w["values"] = "not compared: " + (rec.get("recalc") or "no recalculated values")
        w["value_differences"] = vd[:50]
        out["value_differences"] += len(vd)
        out["workbooks"][tag] = w
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--horizon")
    ap.add_argument("--payloads")
    ap.add_argument("--full")
    a = ap.parse_args()
    (HERE / "reports").mkdir(exist_ok=True)
    if a.horizon:
        r = horizon(a.horizon, a.payloads)
        (HERE / "reports" / f"step6_horizon_{a.horizon}.json").write_text(json.dumps(r, indent=1, default=str))
        print(json.dumps({"status": r["status"], "compared": r["compared"], "declared_display": r["declared_display"],
                          "differences": r["n_differences"]},
                         indent=1, default=str)[:4000])
    if a.full:
        r = full(a.full)
        (HERE / "reports" / f"step6_full_{a.full}.json").write_text(json.dumps(r, indent=1, default=str))
        print({k: r[k] for k in ("formula_differences", "value_differences", "outcome_differences", "declared")},
              "unexplained", r["unexplained"][:10], "workbooks", len(r["workbooks"]))


if __name__ == "__main__":
    main()
