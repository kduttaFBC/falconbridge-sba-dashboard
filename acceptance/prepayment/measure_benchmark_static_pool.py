"""Stream C: size, build time and memory of the release-wide benchmark static pool grid (webapp.benchmark_static_pool).

  measure_benchmark_static_pool.py build RELEASE    fresh build (cache file removed first): time, peak RSS, file size
  measure_benchmark_static_pool.py load RELEASE CERT NAME STATE
        a process that has imported the web application (webapp.app): RSS before / after loading the cached grid and
        after summing one lender's industry-matched triangle and the all-SBA triangle
RSS is read with ps (resident set, MiB); peak RSS with getrusage. The lender's industries are read in a child process
so the lender rows do not enter the measured process.
"""
import gc
import json
import os
import resource
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def rss():
    return int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(os.getpid())])) / 1024


def peak():
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / 2 ** 20 if sys.platform == "darwin" else r / 1024


def main():
    mode, release = sys.argv[1], sys.argv[2]
    out = {"mode": mode}
    if mode == "build":
        from webapp import benchmark_static_pool as BSP
        gc.collect()
        out["rss_before_mib"] = rss()
        path = BSP._grid_path(release)
        if path.exists():
            path.unlink()
        t = time.perf_counter()
        g = BSP.release_grid(release, progress=lambda *_: None)
        out["build_seconds"] = round(time.perf_counter() - t, 1)
        out["peak_rss_mib"] = round(peak(), 1)
        out["rss_after_build_mib"] = round(rss(), 1)
        out["file_bytes"] = path.stat().st_size
        out["array_bytes"] = g.nbytes()
        out["industries"] = len(g.names)
        out["pif_cells"] = len(g.arrays["p_key"])
        out["co_cells"] = len(g.arrays["c_key"])
        out["meta"] = {k: v for k, v in g.meta.items() if k != "signature"}
    else:
        cert, name, state = sys.argv[3:6]
        code = ("import sys, json; sys.path.insert(0, %r); from webapp import generator_bridge as GB; "
                "r = GB.S.extract_bank(%r, %r, %r, cert=%r)['rows']; "
                "print(json.dumps(sorted({x['NaicsDescription'] for x in r})))") % (str(ROOT), name, state, release, cert)
        industries = json.loads(subprocess.check_output([sys.executable, "-c", code]))
        import webapp.app  # noqa: F401  (the web process's imports)
        from webapp import benchmark_static_pool as BSP
        gc.collect()
        r0 = rss()
        t = time.perf_counter()
        g = BSP.release_grid(release, progress=lambda *_: None)
        load_s = time.perf_counter() - t
        gc.collect()
        r1 = rss()
        t = time.perf_counter()
        tri = BSP.benchmark_triangle(g, industries)
        lender_s = time.perf_counter() - t
        gc.collect()
        r2 = rss()
        t = time.perf_counter()
        allsba = BSP.benchmark_triangle(g, None)
        all_s = time.perf_counter() - t
        gc.collect()
        r3 = rss()
        out.update(lender=name, lender_industries=len(industries), rss_after_import_mib=round(r0, 1),
                   rss_after_load_mib=round(r1, 1), added_by_load_mib=round(r1 - r0, 1),
                   added_by_lender_triangle_mib=round(r2 - r1, 1), added_by_all_sba_triangle_mib=round(r3 - r2, 1),
                   load_seconds=round(load_s, 2), lender_triangle_seconds=round(lender_s, 3),
                   all_sba_triangle_seconds=round(all_s, 3), array_bytes=g.nbytes(),
                   lender_benchmark_vintages=len(tri["vintages"]), all_sba_vintages=len(allsba["vintages"]),
                   result_json_bytes=len(json.dumps(tri)), peak_rss_mib=round(peak(), 1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
