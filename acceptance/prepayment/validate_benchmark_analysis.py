"""Stream C acceptance: the PROVISIONAL SBA static pool section (webapp/benchmark_analysis.py) on a real release.

For each lender (default: United Business Bank CA cert 57716, release 2026-09-30):
  1  industry_matched: the section's triangle rows = benchmark_triangle(release grid, the lender's industry rows), every
     field, newest vintage first; its industries = the prepayment benchmark's (PP.panel, C-8) industry count.
     (That the grid restricted to the lender's own rows equals static_pool.compute is validate_benchmark_static_pool.py.)
  2  all_sba: the section's totals equal the release grid's totals summed independently from the raw arrays (cents and
     counts): original $ and loans of the vintage rows, paid-in-full $ and loans, charge-off $ / loans / original $,
     and the date-exceptions row; the by-vintage table sums to the same totals.
  3  by vintage: liquidation (both measures), gross charge-off % and loss severity recomputed from the triangle cells.
  4  loan age: equals loan_age.pooled_curves on the same triangle.
Usage: validate_benchmark_analysis.py RELEASE OUT.json [--lender CERT NAME STATE ...]   Exit code 1 on any difference.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from webapp import benchmark_analysis as BA      # noqa: E402
from webapp import benchmark_static_pool as BSP  # noqa: E402
from webapp import generator_bridge as GB         # noqa: E402
from webapp import loan_age as LA                 # noqa: E402
from webapp import prepayment as PP               # noqa: E402

S, C = GB.S, GB.GC
LENDERS = [("57716", "United Business Bank", "CA")]
REL = 1e-12


def near(a, b):
    if a is None or b is None:
        return a is b
    return abs(a - b) <= REL * max(1.0, abs(a), abs(b))


def grid_totals(g):
    """Independent sum of the raw grid arrays (cents / counts), every industry."""
    A, NV, NVEC, DXV = g.arrays, BSP.NV, BSP.NVEC, BSP.DXV
    t = dict(orig=0, orig_n=0, dx_orig=0, dx_n=0, pif=0, pif_n=0, co=0, co_n=0, co_orig=0)
    for i in range(len(g.names)):
        for v in range(NV):
            base = (i * NV + v) * NVEC
            if v == DXV:
                t["dx_orig"] += A["vec"][base]
                t["dx_n"] += A["vec"][base + 1]
            else:
                t["orig"] += A["vec"][base]
                t["orig_n"] += A["vec"][base + 1]
    for i in range(len(g.names)):
        for s in range(A["p_off"][i], A["p_off"][i + 1]):
            if A["p_key"][s] // BSP.NY != DXV:
                t["pif"] += A["p_v"][s]
                t["pif_n"] += A["p_n"][s]
        for s in range(A["c_off"][i], A["c_off"][i + 1]):
            if A["c_key"][s] // BSP.NY != DXV:
                t["co"] += A["c_v"][s]
                t["co_n"] += A["c_n"][s]
                t["co_orig"] += A["c_o"][s]
    return t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("release")
    ap.add_argument("out")
    ap.add_argument("--lender", nargs=3, action="append", metavar=("CERT", "NAME", "STATE"))
    a = ap.parse_args()
    folder = Path(a.release)
    g = BSP.release_grid(folder, progress=lambda *_: None)
    bad, report = [], {"release": folder.name, "grid_industries": len(g.names), "lenders": []}

    def check(name, ok, detail=""):
        if not ok:
            bad.append(f"{name} {detail}")

    # 2. all_sba totals = grid totals
    s_all = BA.section(g, [], BA.validate({"population": "all_sba"}), q4=True)
    t = grid_totals(g)
    tri = s_all["triangle"]
    sums = {"orig": sum(r["orig_mm"] for r in tri) * 1e8, "orig_n": sum(r["orig_n"] for r in tri),
            "pif": sum(sum(r["pif_mm"]) for r in tri) * 1e8, "pif_n": sum(r["pif_n_total"] for r in tri),
            "co": sum(r["co_total_mm"] for r in tri) * 1e8, "co_n": sum(r["co_n_total"] for r in tri)}
    bv = s_all["by_vintage"]
    bsums = {"orig": sum(r["orig_mm"] for r in bv) * 1e8, "orig_n": sum(r["orig_n"] for r in bv),
             "pif": sum(r["pif_mm"] for r in bv) * 1e8, "pif_n": sum(r["pif_n"] for r in bv),
             "co": sum(r["co_mm"] for r in bv) * 1e8, "co_n": sum(r["co_n"] for r in bv),
             "co_orig": sum(r["co_orig_mm"] for r in bv) * 1e8}
    for k, v in sums.items():
        check(f"all_sba triangle {k}", abs(v - t[k]) <= 0.5 if k in ("orig", "pif", "co") else v == t[k], f"{v} vs {t[k]}")
    for k, v in bsums.items():
        check(f"all_sba by_vintage {k}", abs(v - t[k]) <= 0.5 if k in ("orig", "pif", "co", "co_orig") else v == t[k],
              f"{v} vs {t[k]}")
    check("all_sba population loans", s_all["population"]["loans"] == t["orig_n"])
    check("all_sba date exceptions", s_all["population"]["date_exception_loans"] == t["dx_n"]
          and abs(s_all["population"]["date_exception_orig_mm"] * 1e8 - t["dx_orig"]) <= 0.5)
    check("all_sba industries", s_all["population"]["industries"] == len(g.names))
    report["all_sba"] = {"grid_totals_cents_and_counts": t, "section_triangle_sums": sums, "section_by_vintage_sums": bsums,
                         "loans": s_all["population"]["loans"], "industries": s_all["population"]["industries"],
                         "payload_bytes": len(json.dumps(s_all))}

    for cert, name, state in a.lender or LENDERS:
        ext = S.extract_bank(name, state, folder, cert=cert)
        rows = ext["rows"]
        lists = S.build_lists(rows)
        labels = [x[0] for x in lists["sectors"]] + ([C.NA_SECTOR] if lists["na"] else [])
        as_of = S.snapshot_as_of(lists["as_of_values"], GB.period_date(folder.name))
        labels_live = [x for x in labels if x != C.NA_SECTOR and x.strip()]
        lr = {"lender": f"{name} {state} {cert}", "industries": len(labels), "options": []}
        pp = PP.panel(rows, as_of, PP.release_grid(folder, progress=lambda *_: None))
        check(f"{cert} industries = prepayment benchmark", pp["benchmark"]["industries"] == len(labels))
        for measure in BA.LIQUIDATION_MEASURES:
            for method, partial in (("weighted_observed", False), ("simple_average", True)):
                st = dict(BA.validate({"liquidation_measure": measure}), loan_age=dict(LA.SETTINGS, method=method, include_partial=partial))
                sec = BA.section(g, labels_live, st, na_excluded=True, q4=True)
                check(f"{cert} live industries exclude N/A", sec["population"]["industry_list"] == sorted(labels_live))
                direct = BSP.benchmark_triangle(g, labels_live)
                dv = sorted(direct["vintages"], key=lambda v: -v["year"])
                check(f"{cert} triangle order", [r["year"] for r in sec["triangle"]] == [v["year"] for v in dv])
                cells = 0
                for r, v in zip(sec["triangle"], dv):
                    for k in ("orig_mm", "orig_n", "loans", "pif_mm", "co_mm", "pif_cum", "co_cum", "co_total_mm"):
                        check(f"{cert} {v['year']} {k}", r[k] == v[k])
                        cells += len(v[k]) if isinstance(v[k], list) else 1
                for r, v in zip(sec["by_vintage"], dv):
                    co, co_o, o = sum(v["co_mm"]), sum(v["co_orig_mm"]), v["orig_mm"]
                    check(f"{cert} {v['year']} liq", near(r["liq_pct"], (co_o if measure == "original_amount" else co) / o))
                    check(f"{cert} {v['year']} co%", near(r["co_pct"], co / o) and near(r["co_pct"], v["co_cum"]))
                    check(f"{cert} {v['year']} severity", near(r["severity"], co / co_o if co_o else None))
                pc = LA.pooled_curves(direct, method=method, include_partial=partial, min_loans=10)
                check(f"{cert} loan age", sec["loan_age"]["curves"]["prepay_curve"] == pc["prepay_curve"]
                      and sec["loan_age"]["curves"]["loss_curve"] == pc["loss_curve"])
                lr["options"].append({"liquidation_measure": measure, "method": method, "include_partial": partial,
                                      "triangle_values": cells, "ages": len(pc["ages"]),
                                      "sba_loans": sec["population"]["loans"],
                                      "payload_bytes": len(json.dumps(sec))})
        report["lenders"].append(lr)
    report["differences"] = bad
    Path(a.out).write_text(json.dumps(report, indent=1, default=str))
    print(json.dumps({"differences": len(bad), "first": bad[:10], "all_sba": {k: report["all_sba"][k] for k in
                      ("loans", "industries", "payload_bytes")},
                      "lenders": [{"lender": x["lender"], "industries": x["industries"],
                                   "options": len(x["options"]), "sba_loans": x["options"][0]["sba_loans"],
                                   "payload_bytes": x["options"][0]["payload_bytes"]} for x in report["lenders"]]},
                     indent=1))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
