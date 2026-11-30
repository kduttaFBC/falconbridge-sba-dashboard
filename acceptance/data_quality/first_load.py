"""First dashboard load measurement (no optimisation is made here; measurement only).

Each case runs in a fresh Python process. 'cold' points the generator's disk cache (config.CACHE_DIR) at an EMPTY
temporary folder, so every first-run cost is paid: lender directory, benchmark population, data-quality release scan
and the comparison with the previous release. 'warm-disk' uses the existing disk caches with a fresh process (the
usual first load after a server restart). 'warm' repeats the request in the same process (in-memory caches).
Usage: python acceptance/data_quality/first_load.py   -> reports/first_load.json
"""
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CASES = [("20260930", "FinWise Bank", "UT", "35323"), ("20260930", "Bank of Hope", "CA", "26610"),
         ("20260930", "Wells Fargo Bank National Association", "SD", "3511")]
CHILD = r'''
import json, os, sys, time, resource
sys.path.insert(0, ROOT)
os.environ["FBX_APP_DATA"] = APPDATA
from webapp import generator_bridge as GB
if COLD:
    GB.GC.CACHE_DIR = __import__("pathlib").Path(COLD)
from webapp import analysis as AN
out = {}
t = time.time(); sel = GB.resolve(P, N, S, CERT, None); out["resolve_s"] = round(time.time() - t, 2)
t = time.time(); AN.compute(P, sel, 350000); out["first_compute_s"] = round(time.time() - t, 2)
t = time.time(); AN.dq_release(P); out["dq_release_lookup_s"] = round(time.time() - t, 3)
t = time.time(); AN.compute(P, sel, 1250000); out["second_threshold_s"] = round(time.time() - t, 2)
t = time.time(); AN.compute(P, sel, 350000); out["repeat_s"] = round(time.time() - t, 4)
out["max_rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6, 1)
print(json.dumps(out))
'''


def run(case, cold):
    p, n, s, cert = case
    code = (f"ROOT={str(ROOT)!r}; APPDATA={tempfile.mkdtemp()!r}; COLD={cold!r}; P={p!r}; N={n!r}; S={s!r}; "
            f"CERT={cert!r}\n" + CHILD)
    t = time.time()
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT, timeout=3600)
    res = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 else {"error": r.stderr[-500:]}
    res["process_wall_s"] = round(time.time() - t, 1)
    return res


def main():
    rep = {}
    for case in CASES:
        rep[f"{case[1]} ({case[0]}) cold"] = run(case, tempfile.mkdtemp(prefix="cold_cache_"))
        rep[f"{case[1]} ({case[0]}) warm-disk"] = run(case, "")
        print(case[1], rep[f"{case[1]} ({case[0]}) cold"], rep[f"{case[1]} ({case[0]}) warm-disk"], flush=True)
    (HERE / "reports").mkdir(exist_ok=True)
    (HERE / "reports" / "first_load.json").write_text(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
