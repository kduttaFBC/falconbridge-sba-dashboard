"""Stream B acceptance: pooled cumulative prepayment / loss by loan age (webapp/loan_age.py) on real lenders.

For each lender: the app's dashboard payload (webapp.analysis.compute, Full available history, default threshold)
gives the real static-pool result; loan_age.pooled_curves runs on it for every pooling option (2 methods x partial
year on/off x vintage range all / 2005..2020). Independently, the lender's raw eligible loan rows (the same rows the
app loads: analysis.bank_data -> source_data.extract_bank) are aggregated LOAN BY LOAN in whole cents, without
webapp.static_pool, and every age's contributing vintages, loans, original $, both numerators $ and both % are
compared. Any difference is a FAIL (exit code 1). The added time and memory of pooled_curves are measured.

Usage: validate_loan_age.py OUT.json   (set FBX_APP_DATA to a scratch folder)
"""
import json
import sys
import time
import tracemalloc
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from webapp import analysis as AN          # noqa: E402
from webapp import generator_bridge as GB  # noqa: E402
from webapp import loan_age as LA          # noqa: E402

C, S = GB.GC, GB.S
LENDERS = (("20260930", "United Business Bank", "CA", "57716"), ("20260930", "Bank of Hope", "CA", "26610"),
           ("20260630", "US Metro Bank", "CA", "58310"))
CONFIGS = [dict(method=m, include_partial=p, first_vintage=lo, last_vintage=hi)
           for m in LA.METHODS for p in (False, True) for lo, hi in ((None, None), (2005, 2020))]
FIRST, LAST = C.TEMPLATE_HIDDEN_TAB_FIRST_YEAR, C.TEMPLATE_HIDDEN_TAB_LAST_YEAR


def cents(t):
    t = (t or "").strip()
    return round(float(t) * 100) if t else 0


def loan_level(rows, as_of):
    """Per vintage: loans, original cents, [(paid-in-full year, cents)], [(charge-off year, cents)]; dates after
    the AsOfDate are not events (F4 Date exceptions); loans disbursed after it are in no vintage."""
    d = lambda t: S.parse_date(t) if t and t.strip() else None      # noqa: E731
    out = {}
    for r in rows:
        fd = d(r[C.F_FIRST_DISBURSEMENT])
        if fd is None or fd > as_of or not FIRST <= fd.year <= LAST:
            continue
        g = cents(r["GrossApproval"])
        v = out.setdefault(fd.year, {"loans": 0, "orig": 0, "pif": [], "co": []})
        v["loans"] += 1
        v["orig"] += g
        p, c = d(r["PaidInFullDate"]), d(r["ChargeOffDate"])
        if p and p <= as_of:
            v["pif"].append((p.year, g))
        if c and c <= as_of:
            v["co"].append((c.year, cents(r["GrossChargeOffAmount"])))
    return {y: v for y, v in out.items() if v["orig"]}


def independent(lv, as_of, method, include_partial, first_vintage, last_vintage):
    complete = as_of.year if include_partial else as_of.year - 1
    vs = sorted(y for y in lv if (first_vintage is None or y >= first_vintage)
                and (last_vintage is None or y <= last_vintage))
    ages = []
    for k in range(0, complete - vs[0] + 1 if vs else 0):
        inc = [y for y in vs if y + k <= complete]
        p = {y: sum(g for yr, g in lv[y]["pif"] if yr <= y + k) for y in inc}
        c = {y: sum(a for yr, a in lv[y]["co"] if y <= yr <= y + k) for y in inc}
        orig = sum(lv[y]["orig"] for y in inc)
        if method == "weighted_observed":
            pp, cc = sum(p.values()) / orig, sum(c.values()) / orig
        else:
            pp = sum(p[y] / lv[y]["orig"] for y in inc) / len(inc)
            cc = sum(c[y] / lv[y]["orig"] for y in inc) / len(inc)
        ages.append({"age": k, "vintages": inc, "loans": sum(lv[y]["loans"] for y in inc), "orig_mm": orig / 1e8,
                     "prepay_num_mm": sum(p.values()) / 1e8, "loss_num_mm": sum(c.values()) / 1e8,
                     "prepay_pct": pp, "loss_pct": cc})
    return ages


def close(a, b, rel=1e-9):
    return abs(a - b) <= rel * max(1.0, abs(b))


def main():
    out_path = Path(sys.argv[1])
    report, fails_all = [], 0
    for period, name, state, cert in LENDERS:
        sel = GB.resolve(period, name, state, cert=cert)
        p = AN.compute(period, sel, C.BENCHMARK_STANDARD_MIN)
        sp, as_of = p["static_pool"], date.fromisoformat(p["criteria"]["as_of"])
        ext, _ = AN.bank_data(period, sel)
        lv = loan_level(ext["rows"], as_of)
        fails, cells, timing = [], 0, []
        if sp["excluded_loans"]:
            fails.append({"excluded_loans": sp["excluded_loans"]})
        for cfg in CONFIGS:
            tracemalloc.start()
            t0 = time.perf_counter()
            got = LA.pooled_curves(sp, **cfg)
            dt = time.perf_counter() - t0
            peak = tracemalloc.get_traced_memory()[1]
            tracemalloc.stop()
            timing.append({"config": cfg, "seconds": dt, "peak_bytes": peak,
                           "result_json_bytes": len(json.dumps(got))})
            want = independent(lv, as_of, **cfg)
            if len(got["ages"]) != len(want):
                fails.append({"config": cfg, "ages": [len(got["ages"]), len(want)]})
                continue
            for g, w in zip(got["ages"], want):
                for key in ("vintages", "loans"):
                    cells += 1
                    if g[key] != w[key]:
                        fails.append({"config": cfg, "age": g["age"], "key": key, "loan_age": g[key], "loans": w[key]})
                for key in ("orig_mm", "prepay_num_mm", "loss_num_mm", "prepay_pct", "loss_pct"):
                    cells += 1
                    if not close(g[key], w[key]):
                        fails.append({"config": cfg, "age": g["age"], "key": key, "loan_age": g[key], "loans": w[key]})
        dflt = LA.pooled_curves(sp)
        example = [{k: a[k] for k in ("age", "n_vintages", "loans", "orig_mm", "prepay_num_mm", "prepay_pct",
                                      "loss_num_mm", "loss_pct", "below_min_loans")} | {
                        "vintages": f"{a['vintages'][0]}-{a['vintages'][-1]}"} for a in dflt["ages"][:11]]
        fails_all += len(fails)
        report.append({"period": period, "lender": name, "state": state, "cert": cert, "as_of": as_of.isoformat(),
                       "static_pool_vintages": len(sp["vintages"]), "loan_level_vintages": len(lv),
                       "loans_in_vintages": sum(v["loans"] for v in lv.values()), "configs": len(CONFIGS),
                       "cells_compared": cells, "fails": len(fails), "first_fails": fails[:20],
                       "max_seconds": max(t["seconds"] for t in timing),
                       "max_peak_bytes": max(t["peak_bytes"] for t in timing),
                       "max_result_json_bytes": max(t["result_json_bytes"] for t in timing),
                       "default_weighted_observed_ages_0_10": example})
        print(f"{name} ({period}): {cells} cells, {len(fails)} differences, "
              f"pooled_curves <= {report[-1]['max_seconds'] * 1000:.2f} ms, peak <= {report[-1]['max_peak_bytes']} B",
              flush=True)
    out_path.write_text(json.dumps(report, indent=1, default=str))
    return 1 if fails_all else 0


if __name__ == "__main__":
    sys.exit(main())
