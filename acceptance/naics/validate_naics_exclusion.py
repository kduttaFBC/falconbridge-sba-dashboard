"""R-5 acceptance (PROVISIONAL, pending client confirmation): industry tables without N/A / missing NAICS.

For United Business Bank (57716 CA) and Bank of Hope (26610 CA) on the 2026-09-30 release and US Metro Bank (58310 CA)
on 2026-06-30, the dashboard's provisional industry views (webapp/naics_exclusion.py, default settings, switch on) are
compared with an INDEPENDENT loan-level recomputation that reads the FOIA CSV files directly (own reader, own
eligibility rule, own grouping; no generator or webapp calculation):

  * Industries tab: per industry loans, gross, guaranteed, defaulted loans / original / gross charge-off, share of
    classified gross; the excluded totals; classified + excluded = portfolio;
  * Lending Activity: industry-by-origination-year cells (loans, gross, unguaranteed), the concentration series
    (industries, largest, largest five, the five names) and the year-by-year reconciliation;
  * Prepayments & liquidations: the industry table of the last complete year (estimated opening balance, paid in full,
    charged off, rates) by an independent roll-forward;
  * Executive Portfolio: the largest-industry share, largest-five share and industry count quoted in the observation.

    FBX_APP_DATA=$(mktemp -d) .venv/bin/python acceptance/naics/validate_naics_exclusion.py [--out FILE]
Exit 0 only with 0 differences.
"""
import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
LENDERS = (("20260930", "United Business Bank", "CA", "57716"), ("20260930", "Bank of Hope", "CA", "26610"),
           ("20260630", "US Metro Bank", "CA", "58310"))
DEFAULT_STATUS = {"CHGOFF", "CLSLN"}
TOL = 1e-6


def num(t):
    t = (t or "").strip().replace(",", "")
    return float(t) if t else 0.0


def day(t):
    t = (t or "").strip()
    if not t:
        return None
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", t)
    return date(int(m[3]), int(m[1]), int(m[2])) if m else None


def cert_of(t):
    t = t.strip()
    return str(int(t)) if t.isdigit() else t


def load(release, name, state, cert):
    """The lender's eligible loans, read straight from the release CSV files."""
    csv.field_size_limit(1 << 30)
    out = []
    for f in sorted((ROOT / "source_data" / release).glob("FOIA*7a*.csv")):
        with open(f, newline="", encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                if r["BankName"] != name or r["BankState"] != state or cert_of(r["BankFDICNumber"]) != cert:
                    continue
                st = r["LoanStatus"].strip()
                if not st or st == "CANCLD" or not r["FirstDisbursementDate"].strip():
                    continue
                out.append(r)
    return out


def excluded(desc):
    return desc == "N/A" or desc.strip() == ""


def recompute(rows, as_of, last_full):
    ind = defaultdict(lambda: defaultdict(float))
    iy = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))
    pp = defaultdict(lambda: {"orig": defaultdict(float), "pif": defaultdict(float), "co": defaultdict(float),
                              "pif_n": defaultdict(int), "co_n": defaultdict(int)})
    year_all = defaultdict(lambda: defaultdict(float))
    for r in rows:
        d = r["NaicsDescription"]
        g, gu = num(r["GrossApproval"]), num(r["SBAGuaranteedApproval"])
        dflt = r["LoanStatus"].strip() in DEFAULT_STATUS
        a = ind[d]
        a["loans"] += 1
        a["orig"] += g
        a["guar"] += gu
        if dflt:
            a["chgoff"] += 1
            a["chgoff_orig"] += g
            a["chgoff_amt"] += num(r["GrossChargeOffAmount"])
        fd = day(r["FirstDisbursementDate"])
        if fd <= as_of:
            key = d or "N/A"                                       # Lending Activity groups a blank description as N/A
            c = iy[key][fd.year]
            c["loans"] += 1
            c["gross"] += g
            c["unguar"] += g - gu
            ya = year_all[fd.year]
            ya["loans"] += 1
            ya["gross"] += g
            ya["unguar"] += g - gu
            p = pp[d]
            p["orig"][fd.year] += g
            pif, co = day(r["PaidInFullDate"]), day(r["ChargeOffDate"])
            if pif and pif <= as_of:
                p["pif"][pif.year] += g
                p["pif_n"][pif.year] += 1
            if co and co <= as_of:
                p["co"][co.year] += g
                p["co_n"][co.year] += 1
    prepay = {}
    for k, p in pp.items():
        opening = sum(p["orig"][y] - p["pif"][y] - p["co"][y] for y in set(p["orig"]) | set(p["pif"]) | set(p["co"])
                      if y < last_full)
        if opening:
            prepay[k] = {"opening": opening, "pif": p["pif"][last_full], "co": p["co"][last_full],
                         "pif_rate": p["pif"][last_full] / opening, "liq_rate": p["co"][last_full] / opening}
    return ind, iy, year_all, prepay


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    a = ap.parse_args()
    from webapp import settings
    settings.ENABLE_PENDING_METHODOLOGY = True                     # this process only: the provisional views
    from webapp import analysis as AN, generator_bridge as GB, naics_exclusion as NX
    assert NX.NAICS_SETTINGS == NX.DEFAULTS, "run with the default FBX_NAICS_SETTINGS"
    report, diffs, n = {}, [], [0]

    def check(tag, got, want):
        n[0] += 1
        ok = (got == want) if not isinstance(want, float) else abs((got or 0) - want) <= TOL * max(1.0, abs(want))
        if not ok:
            diffs.append((tag, got, want))
        return ok
    for release, name, state, cert in LENDERS:
        sel = GB.resolve(release, name, state, cert, None)
        h = AN.horizon(release)
        d = NX.display_payload(release, sel, AN.compute(release, sel, 350000, h), h)
        V = d["provisional_naics"]["views"]
        as_of = date.fromisoformat(d["criteria"]["as_of"])
        last_full = d["prepayment"]["last_complete_year"]
        rows = load(release, name, state, cert)
        ind, iy, year_all, prepay = recompute(rows, as_of, last_full)
        L = f"{name} ({cert} {state}, {release})"
        # ---- Industries tab
        cls = {k: v for k, v in ind.items() if not excluded(k)}
        exc = {k: v for k, v in ind.items() if excluded(k)}
        cls_orig = sum(v["orig"] for v in cls.values())
        shown = {r["name"]: r for r in V["industries_tab"]["rows"] if r["loans"]}
        check(f"{L} industries: set", sorted(shown), sorted(cls))
        for k, v in cls.items():
            r = shown.get(k, {})
            for m in ("loans", "orig", "guar", "chgoff", "chgoff_orig", "chgoff_amt"):
                check(f"{L} industries: {k}.{m}", r.get(m), float(v[m]) if m not in ("loans", "chgoff") else int(v[m]))
            check(f"{L} industries: {k}.share", r.get("share"), v["orig"] / cls_orig)
        rec = V["industries_tab"]["reconcile"]
        ex_l, ex_g = int(sum(v["loans"] for v in exc.values())), sum(v["orig"] for v in exc.values())
        check(f"{L} excluded loans", rec["excluded"]["loans"], ex_l)
        check(f"{L} excluded gross", rec["excluded"]["orig"], ex_g)
        check(f"{L} portfolio loans", rec["portfolio"]["loans"], len(rows))
        check(f"{L} portfolio gross", rec["portfolio"]["orig"], sum(num(r["GrossApproval"]) for r in rows))
        for m in NX.ADDITIVE:
            check(f"{L} reconcile industries {m}", rec["classified"][m] + rec["excluded"][m], float(rec["portfolio"][m]))
        check(f"{L} shares sum", sum(r["share"] for r in shown.values()), 1.0)
        # ---- Lending Activity
        act = d["activity"]
        got_iy = {r["name"]: r["cells"] for r in act["industry_year"]["industries"]}
        want_iy = {k: v for k, v in iy.items() if not excluded(k)}
        check(f"{L} activity: industry set", sorted(got_iy), sorted(want_iy))
        for k, ys in want_iy.items():
            for y, c in ys.items():
                for m in ("loans", "gross", "unguar"):
                    check(f"{L} activity: {k} {y} {m}", (got_iy.get(k, {}).get(str(y)) or {}).get(m),
                          float(c[m]) if m != "loans" else int(c[m]))
        recy = {x["year"]: x for x in V["lending_activity"]["reconcile"]["by_year"]}
        for c in act["concentration_by_year"]:
            y = c["year"]
            gs = sorted(((k, ys[y]["gross"]) for k, ys in want_iy.items() if y in ys), key=lambda kv: (-kv[1], kv[0]))
            tg = sum(g for _, g in gs)
            check(f"{L} conc {y} industries", c["industries"], len(gs))
            check(f"{L} conc {y} gross", c["gross"], float(tg))
            if tg:
                check(f"{L} conc {y} top1", c["top1"], gs[0][1] / tg)
                check(f"{L} conc {y} top5", c["top5"], sum(g for _, g in gs[:5]) / tg)
                check(f"{L} conc {y} names", [t["name"] for t in c["top"]], [k for k, _ in gs[:5]])
            for m in ("loans", "gross", "unguar"):
                check(f"{L} activity reconcile {y} {m}", recy[y]["classified"][m] + recy[y]["excluded"][m],
                      float(year_all[y][m]))
        # ---- Prepayments & liquidations, last complete year
        got_pp = {r["name"]: r for r in d["prepayment"]["industries"]}
        want_pp = {k: v for k, v in prepay.items() if not excluded(k)}
        check(f"{L} prepayment: industry set", sorted(got_pp), sorted(want_pp))
        for k, v in want_pp.items():
            for m in ("opening", "pif", "co", "pif_rate", "liq_rate"):
                check(f"{L} prepayment: {k}.{m}", (got_pp.get(k) or {}).get(m), float(v[m]))
        prec = V["prepayment_industry"]["reconcile"]
        for m in NX.PP_ADDITIVE + ("loans", "gross"):
            check(f"{L} prepayment reconcile {m}", prec["classified"][m] + prec["excluded"][m],
                  float(prec["portfolio"][m]))
        check(f"{L} prepayment excluded loans", prec["excluded"]["loans"], ex_l)
        # ---- Executive Portfolio observation
        top = sorted(cls.items(), key=lambda kv: -kv[1]["orig"])
        line = next(ln["text"] for ln in d["insights"]["groups"]["total"]["lines"] if ln["kind"] == "industry")
        want_line = (f"Largest industry {top[0][0]}, {top[0][1]['orig'] / cls_orig * 100:.2f}% of original gross amount "
                     f"of classified loans; largest five industries "
                     f"{sum(v['orig'] for _, v in top[:5]) / cls_orig * 100:.2f}%; {len(top):,} industries with loans.")
        check(f"{L} insights line", line, want_line)
        recl = next(ln["text"] for ln in d["insights"]["groups"]["total"]["lines"]
                    if ln["label"] == "Industry analysis (provisional)")
        check(f"{L} insights reconcile line", recl, f"{NX.LABEL}. " + NX.reconcile_text(
            ex_l, ex_g, len(rows), sum(num(r["GrossApproval"]) for r in rows), NX.DEFAULTS))
        report[L] = {"eligible_loans": len(rows), "eligible_gross": sum(num(r["GrossApproval"]) for r in rows),
                     "excluded_loans": ex_l, "excluded_gross": ex_g, "excluded_industries": sorted(exc),
                     "classified_industries": len(cls), "prepayment_year": last_full,
                     "prepayment_industries_shown": len(want_pp), "reconcile_text": rec["text"],
                     "insights_line": line, "blank_code_in_named_industry":
                         sum(1 for r in rows if not r["NaicsCode"].strip() and not excluded(r["NaicsDescription"])),
                     "named_code_under_na": sum(1 for r in rows if r["NaicsCode"].strip() and excluded(r["NaicsDescription"]))}
        check(f"{L} blank NaicsCode under a named industry", report[L]["blank_code_in_named_industry"], 0)
    report["checks"] = n[0]
    report["differences"] = len(diffs)
    report["first_differences"] = [list(map(str, x)) for x in diffs[:20]]
    text = json.dumps(report, indent=1, default=str)
    print(text)
    if a.out:
        Path(a.out).write_text(text)
    print(f"\nDIFFERENCES: {len(diffs)}")
    return 1 if diffs else 0


if __name__ == "__main__":
    sys.exit(main())
