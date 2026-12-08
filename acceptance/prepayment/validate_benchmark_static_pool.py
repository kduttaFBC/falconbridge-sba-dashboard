"""Stream C acceptance: the release-wide benchmark static pool grid (webapp.benchmark_static_pool) against the validated
lender static pool (webapp.static_pool.compute, the dashboard's ChargeOffsByVintage), on a real release.

For each lender (default: United Business Bank CA cert 57716 and US Metro Bank CA cert 58310):
  A  static_pool.compute(lender rows, the lender's industries, AsOfDate, PerformanceSummary vintage loan counts)
  B  benchmark_triangle(grid_from_rows(lender rows), the lender's industries)                  (lender-row path)
  C  benchmark_triangle(grid streamed from the release files, restricted to the lender's records)   (streaming path)
  A, B and C are compared cell by cell (every key static_pool returns). Amounts in the grid are whole cents, so B and C
  are exact sums; A adds floats in sheet order, so a cell may differ by rounding (|diff| <= 1e-9 relative is a match;
  exact matches are counted separately).
Release-wide:
  - additivity: the sum over all industries equals a grid streamed with no industry key (exact, in cents and counts)
  - the cached release grid (release_grid) equals a fresh streamed grid
  - Orig and loan counts by vintage equal webapp.prepayment's release grid (an independent accumulator)
  - each lender's industry-matched benchmark triangle is summarised (industries, loans, cells)
Usage: validate_benchmark_static_pool.py RELEASE OUT.json [--lender CERT NAME STATE ...]
Exit code 1 on any difference.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from webapp import benchmark_static_pool as BSP   # noqa: E402
from webapp import generator_bridge as GB          # noqa: E402
from webapp import static_pool as SP               # noqa: E402

S, C, TA = GB.S, GB.GC, GB.TA
TOL = 1e-9
LENDERS = [("57716", "United Business Bank", "CA"), ("58310", "US Metro Bank", "CA")]


class Cmp:
    def __init__(self):
        self.cells = self.exact = 0
        self.max_rel = 0.0
        self.bad = []

    def cell(self, path, a, b):
        self.cells += 1
        if a == b:
            self.exact += 1
            return
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
            rel = abs(a - b) / max(1.0, abs(b))
            self.max_rel = max(self.max_rel, rel)
            if rel <= TOL:
                return
        self.bad.append((path, a, b))

    def walk(self, path, a, b):
        if isinstance(b, dict):
            if not isinstance(a, dict):
                return self.bad.append((path, "not a dict", None))
            for k in b:                               # every key static_pool returns (the grid adds counts)
                self.walk(f"{path}.{k}", a.get(k, "<missing>"), b[k])
        elif isinstance(b, list):
            if not isinstance(a, list) or len(a) != len(b):
                return self.bad.append((path, "length", (len(a) if isinstance(a, list) else a, len(b))))
            for i, (x, y) in enumerate(zip(a, b)):
                self.walk(f"{path}[{i}]", x, y)
        else:
            self.cell(path, a, b)

    def result(self):
        return {"cells": self.cells, "exact": self.exact, "within_tolerance": self.cells - self.exact - len(self.bad),
                "max_relative_difference": self.max_rel, "differences": len(self.bad), "first": self.bad[:20]}


def compare(got, want):
    c = Cmp()
    if [v["year"] for v in got["vintages"]] != [v["year"] for v in want["vintages"]]:
        c.bad.append(("vintages", [v["year"] for v in got["vintages"]], [v["year"] for v in want["vintages"]]))
    else:
        c.walk("sp", got, want)
    return c.result()


def lender_inputs(release, cert, name, state):
    """The dashboard's inputs to static_pool.compute (webapp.analysis._compute, Full available history)."""
    from webapp import analysis as A
    ext = S.extract_bank(name, state, release, cert=cert)
    rows = ext["rows"]
    lists = S.build_lists(rows)
    as_of = S.snapshot_as_of(lists["as_of_values"], GB.period_date(Path(release).name))
    labels = [s[0] for s in lists["sectors"]] + ([C.NA_SECTOR] if lists["na"] else [])
    sm = A.status_map()
    by_v = {}
    for r in rows:
        v = TA.vintage_of(r, as_of)
        by_v.setdefault(v, []).append(r)
    vintage_loans = {v: TA.measures(rs, sm, as_of)["loans"] for v, rs in by_v.items() if v != TA.DX}
    return rows, labels, as_of, vintage_loans, ext


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("release")
    ap.add_argument("out")
    ap.add_argument("--lender", nargs=3, action="append", metavar=("CERT", "NAME", "STATE"))
    a = ap.parse_args()
    lenders = [tuple(x) for x in a.lender] if a.lender else LENDERS
    out, failed = {"release": a.release, "lenders": {}}, False

    t = time.perf_counter()
    cached = BSP.release_grid(a.release, progress=lambda *_: None)
    out["release_grid_seconds"] = round(time.perf_counter() - t, 2)
    sel = lambda cert, name, state: (lambda row, ix: row[ix[C.F_BANK_NAME]] == name and          # noqa: E731
                                     row[ix[C.F_BANK_STATE]] == state and S.norm_id(row[ix[C.F_FDIC_CERT]]) == cert)
    consumers = [(None, None), (None, lambda row, ix: "")] + [(sel(*x), None) for x in lenders]
    t = time.perf_counter()
    grids = BSP.stream(a.release, consumers, progress=lambda *_: None)
    out["stream_seconds"] = round(time.perf_counter() - t, 1)
    full, unkeyed, streamed = grids[0], grids[1], grids[2:]

    # release-wide checks
    ta, tb = BSP.totals(full), BSP.totals(unkeyed)
    add = {"vec": ta["vec"] == tb["vec"], "pif": ta["pif"] == tb["pif"], "co": ta["co"] == tb["co"],
           "pif_cells_total": len(ta["pif"]), "co_cells_total": len(ta["co"]),
           "triangle_equal": BSP.benchmark_triangle(full) == BSP.benchmark_triangle(unkeyed)}
    out["additivity"] = add
    failed |= not all(v for k, v in add.items() if not k.endswith("_total"))
    out["cached_equals_fresh"] = cached.arrays == full.arrays and cached.names == full.names
    failed |= not out["cached_equals_fresh"]
    out["grid"] = {"industries": len(full.names), "pif_cells": len(full.arrays["p_key"]),
                   "co_cells": len(full.arrays["c_key"]), "array_bytes": full.nbytes(),
                   "meta": {k: v for k, v in full.meta.items() if k != "signature"},
                   "loans_in_rows": sum(BSP.totals(full)["vec"][v * BSP.NVEC + 1] for v in range(BSP.NV)),
                   "loans_vintage_before_1991": sum(full.arrays["out_of_range"])}

    # independent accumulator: webapp.prepayment's release grid (Orig and loans by vintage, all industries)
    from webapp import prepayment as PP
    pg = PP.add(PP.release_grid(a.release, progress=lambda *_: None)["industries"])
    vec, diffs = ta["vec"], []
    for i, y in enumerate(BSP.YEARS):
        mine_o, mine_n = vec[i * BSP.NVEC] / 100, vec[i * BSP.NVEC + 1]
        if abs(mine_o - pg["orig"].get(y, 0.0)) > 0.005 or mine_n != pg["orig_n"].get(y, 0):
            diffs.append((y, mine_o, pg["orig"].get(y), mine_n, pg["orig_n"].get(y)))
    dx_n = vec[BSP.DXV * BSP.NVEC + 1]
    out["vs_prepayment_grid"] = {"vintages_compared": len(BSP.YEARS), "differences": diffs,
                                 "date_exception_loans": dx_n, "prepayment_dx_disbursed_after": pg["dx_disbursed_after"]}
    failed |= bool(diffs) or dx_n != pg["dx_disbursed_after"]

    for (cert, name, state), sg in zip(lenders, streamed):
        rows, labels, as_of, vl, ext = lender_inputs(a.release, cert, name, state)
        assert as_of == full.as_of
        want = SP.compute(rows, labels, as_of, vl)
        rg = BSP.grid_from_rows(rows, as_of)
        b = BSP.benchmark_triangle(rg, labels, vintage_loans=vl)
        c = BSP.benchmark_triangle(sg, labels, vintage_loans=vl)
        c_default = BSP.benchmark_triangle(sg, labels)          # the grid's own PerformanceSummary loan counts
        bench = BSP.benchmark_triangle(full, labels)
        res = {"name": name, "state": state, "cert": cert, "eligible_loans": len(rows),
               "industries": len(labels), "vintages_shown": len(want["vintages"]),
               "row_path_vs_static_pool": compare(b, want), "streaming_path_vs_static_pool": compare(c, want),
               "grid_loan_counts_equal_performance_summary":
                   [v["loans"] for v in c_default["vintages"]] == [v["loans"] for v in want["vintages"]],
               "row_and_streamed_grids_identical": rg.arrays == sg.arrays and rg.names == sg.names,
               "industry_matched_benchmark": {
                   "industries_missing": bench["population"]["industries_missing"],
                   "loans_in_rows": bench["population"]["loans_in_rows"],
                   "excluded_loans_other_industries": bench["excluded_loans"],
                   "vintages": len(bench["vintages"]),
                   "lender_share_of_orig_every_vintage_le_1": all(
                       v["orig_mm"] <= bv["orig_mm"] + 1e-9 for v in want["vintages"]
                       for bv in bench["vintages"] if bv["year"] == v["year"])}}
        for k in ("row_path_vs_static_pool", "streaming_path_vs_static_pool"):
            failed |= res[k]["differences"] > 0
        failed |= not (res["grid_loan_counts_equal_performance_summary"] and res["row_and_streamed_grids_identical"])
        failed |= bool(res["industry_matched_benchmark"]["industries_missing"])
        out["lenders"][name] = res
        del rows, ext
    out["result"] = "FAIL" if failed else "PASS"
    Path(a.out).write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps(out, indent=1, default=str))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
