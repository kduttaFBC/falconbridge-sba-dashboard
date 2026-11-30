"""Independent oracle for the analysis horizon (Step 4): population membership and financial calculations.

Imports NOTHING from the application. Restated rules (Horizon assessment revision 2, approved D1-D7):
  window       Last N years = AsOfDate minus N years plus one day .. AsOfDate; FY2000 onward = 1999-10-01 .. AsOfDate;
               custom = given; inclusive at both ends; on ApprovalDate
  bank         eligible loans of the lender approved in the window; measures as in oracle.py (step3 rules: valid-age
               average, Date exceptions vintage key); FY2000 block = window AND ApprovalFiscalYear >= 2000
  benchmark    FY >= 2000, eligible, approved in the window; industries = the lender's NaicsDescription values AMONG
               ITS LOANS IN THE WINDOW (D4); row 6 = template weighting
  data quality lender exception loans whose published ApprovalDate is in the window
Usage: python acceptance/data_quality/oracle_horizon.py  -> oracle_horizon/<release>.json.gz
"""
import bisect
import gzip
import json
import os
import sys
from collections import defaultdict
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import oracle as O  # noqa: E402  - the independent oracle's own readers (no application code)

O.RULES = "step3"
WINDOWS = {"5y": None, "10y": None, "20y": None, "fy2000": None, "custom_2006_2012": ("2006-10-01", "2012-09-30"),
           "boundary_day": ("2016-10-01", "2016-10-01"), "pre_fy2000": ("1995-01-01", "2001-12-31")}


def window(kind, as_of):
    if WINDOWS[kind]:
        s, e = WINDOWS[kind]
        return date.fromisoformat(s), date.fromisoformat(e)
    if kind == "fy2000":
        return date(1999, 10, 1), as_of
    if kind.endswith("y"):
        n = int(kind[:-1])
        return date(as_of.year - n, as_of.month, as_of.day) + timedelta(days=1), as_of
    s, e = WINDOWS[kind]
    return date.fromisoformat(s), date.fromisoformat(e)


def run(release):
    import csv
    import glob
    folder = os.path.join(O.ROOT, "source_data", release)
    as_of = date(int(release[:4]), int(release[4:6]), int(release[6:]))
    sm = O.status_map()
    want = {(n, s): (slug, c) for slug, n, s, c in O.LENDERS}
    lender_rows = defaultdict(list)
    undisb = defaultdict(list)                         # approved, not cancelled, no FirstDisbursementDate
    bench = []                                         # (approval ordinal, ind casefold, gross, chg, co_amt)
    for path in sorted(glob.glob(os.path.join(folder, "FOIA*7a*.csv"))):
        with open(path, encoding="utf-8", newline="") as f:
            rd = csv.reader(f)
            h = next(rd)
            for vals in rd:
                r = dict(zip(h, vals))
                st = r["LoanStatus"].strip()
                key = (r["BankName"], r["BankState"])
                if st not in ("", "CANCLD") and not r["FirstDisbursementDate"].strip() and key in want:
                    slug, c = want[key]
                    if not c or O.cert_norm(r["BankFDICNumber"]) == c:
                        undisb[slug].append((r["ApprovalDate"].strip()[:10], O.money(r["GrossApproval"])))
                if st in ("", "CANCLD") or not r["FirstDisbursementDate"].strip():
                    continue
                if key in want:
                    slug, c = want[key]
                    if not c or O.cert_norm(r["BankFDICNumber"]) == c:
                        r["_key"] = O.rkey(vals)
                        lender_rows[slug].append(r)
                fy_t = r["ApprovalFiscalYear"].strip()
                if fy_t and float(fy_t) >= 2000:
                    ad = O.d(r["ApprovalDate"])
                    bench.append((ad.toordinal() if ad else 0, (r["NaicsDescription"] or "N/A").casefold(),
                                  O.whole(r["GrossApproval"]), O.d(r["ChargeOffDate"]) is not None,
                                  O.whole(r["GrossChargeOffAmount"])))
    bench.sort(key=lambda x: x[0])
    ords = [b[0] for b in bench]
    out = {"release": release, "as_of": as_of.isoformat(), "windows": {}, "lenders": {}}
    for wk in WINDOWS:
        s, e = window(wk, as_of)
        out["windows"][wk] = [s.isoformat(), e.isoformat()]
        lo, hi = bisect.bisect_left(ords, s.toordinal()), bisect.bisect_right(ords, e.toordinal())
        # per industry: [H, K, N, Q, T] for total and for size groups at each threshold
        sec = defaultdict(lambda: defaultdict(lambda: [0, 0, 0, 0, 0]))
        for _, ind, gross, chg, co in bench[lo:hi]:
            groups = ["total"] + [f"{'above' if gross > t else 'below'}_{t}" for t in O.THRESHOLDS]
            for g in groups:
                v = sec[g][ind]
                v[0] += 1; v[1] += chg; v[2] += gross; v[3] += gross if chg else 0; v[4] += co
        for slug, n, st_, c in O.LENDERS:
            allr = lender_rows.get(slug, [])
            placeable = [r for r in allr if r["ApprovalDate"].strip()]
            excluded = [r for r in allr if not r["ApprovalDate"].strip()]
            rows = [r for r in placeable if s <= O.d(r["ApprovalDate"]) <= e]
            vk = lambda r: "Date exceptions" if O.d(r["FirstDisbursementDate"]) > as_of else str(O.d(r["FirstDisbursementDate"]).year)  # noqa: E731
            cov_all, cov_in = defaultdict(int), defaultdict(int)
            for r in allr:
                cov_all[vk(r)] += 1
            for r in rows:
                cov_in[vk(r)] += 1
            ud = [x for x in undisb.get(slug, []) if x[0] and s.isoformat() <= x[0] <= e.isoformat()]
            inds = {(r["NaicsDescription"] or "N/A").casefold() for r in rows}
            # Step 6: the loans themselves, for the workbook FOIA-tab membership comparison (regress6.py)
            out.setdefault("rows", {})[f"{slug}_{wk}"] = sorted("|".join((
                O.d(r["ApprovalDate"]).isoformat(), O.d(r["FirstDisbursementDate"]).isoformat(),
                f"{O.money(r['GrossApproval']):.2f}", f"{O.money(r['SBAGuaranteedApproval']):.2f}",
                r["LoanStatus"].strip())) for r in rows)
            for t in O.THRESHOLDS:
                res = {"in_horizon": len(rows), "blocks": {}, "membership": {}, "benchmark": {},
                       "coverage": {k: [cov_in.get(k, 0), n] for k, n in cov_all.items()},
                       "undisbursed": [len(ud), sum(x[1] for x in ud)], "excluded": len(excluded),
                       "industries": len(inds)}
                for hname in ("full", "fy2000"):
                    hrows = [r for r in rows if hname == "full" or (r["ApprovalFiscalYear"].strip() and float(r["ApprovalFiscalYear"]) >= 2000)]
                    for gname in ("total", "above", "below"):
                        sel = [r for r in hrows if gname == "total" or (O.whole(r["GrossApproval"]) > t) == (gname == "above")]
                        res["blocks"][f"{hname}.{gname}"] = O.bank_measures(sel, as_of, sm)
                        res["membership"][f"{hname}.{gname}"] = sorted(r["_key"] for r in sel)
                for gname in ("total", "above", "below"):
                    book = sec["total"] if gname == "total" else sec[f"{gname}_{t}"]
                    rows6 = [book[i] for i in inds if i in book]
                    N = sum(v[2] for v in rows6); D = sum(v[1] for v in rows6); H = sum(v[0] for v in rows6)
                    sev_w = sum(((v[4] / v[2]) / (v[3] / v[2])) * v[1] for v in rows6 if v[2] and v[4] and v[3])
                    cd = sum(v[3] for v in rows6) / N if N else "n/a"
                    sv = sev_w / D if D else "n/a"
                    res["benchmark"][gname] = {"loans": H, "orig": N, "chgoff": D, "cum_def": cd, "severity": sv,
                                               "cum_loss": cd * sv if "n/a" not in (cd, sv) else "n/a"}
                out["lenders"][f"{slug}_{t}_{wk}"] = res
    return out


def main():
    os.makedirs(os.path.join(HERE, "oracle_horizon"), exist_ok=True)
    for rel in ("20260930", "20260630"):
        res = run(rel)
        with gzip.open(os.path.join(HERE, "oracle_horizon", f"{rel}.json.gz"), "wt", encoding="utf-8") as f:
            json.dump(res, f, default=str)
        print(rel, "windows", res["windows"], flush=True)


if __name__ == "__main__":
    main()
