"""Background job time limit investigation (no change to the limit).

  python acceptance/data_quality/job_timing.py --label job_timing [--load N]

Runs the web application's own job runner (webapp.app.runner: separate worker process, wall-clock limit
settings.JOB_TIMEOUT, unchanged at 300 s) for a fixed set of selections, in an isolated application data folder, and
records the time of every worker log line (phase breakdown) and the outcome. --load N starts N CPU-bound processes for
the duration, to reproduce contention like the Step 6 evidence runs (about 15 concurrent processes).
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
SELECTIONS = [
    ("bankofhope_custom_2006_2012", {"period": "20260930", "bank_name": "Bank of Hope", "bank_state": "CA", "cert": "26610",
                                     "location_ids": None, "threshold": 350000},
     ("custom", "2006-10-01", "2012-09-30")),
    ("grasshopper_5y", {"period": "20260930", "bank_name": "Grasshopper Bank National Association", "bank_state": "NY",
                        "cert": "59113", "location_ids": None, "threshold": 350000}, ("5y",)),
    ("wellsfargo_fy2000", {"period": "20260930", "bank_name": "Wells Fargo Bank National Association", "bank_state": "SD",
                           "cert": "3511", "location_ids": None, "threshold": 350000}, ("fy2000",)),
    ("wellsfargo_full", {"period": "20260930", "bank_name": "Wells Fargo Bank National Association", "bank_state": "SD",
                         "cert": "3511", "location_ids": None, "threshold": 350000}, ("full",)),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--load", type=int, default=0)
    a = ap.parse_args()
    out = HERE / "runs" / a.label
    os.environ["FBX_APP_DATA"] = str(out / "app_data")
    from webapp import analysis as AN
    from webapp import app as A
    from webapp import settings
    hogs = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(a.load)]
    results = []
    try:
        for name, params, spec in SELECTIONS:
            h = AN.horizon(params["period"], *spec)
            job = {"id": f"{a.load:016x}{len(results):016x}", "owner": "timing", "params": {**params, "horizon": A.job_horizon(h)}}
            d = settings.JOBS_DIR / job["id"]
            d.mkdir(parents=True, exist_ok=True)
            (d / "job.json").write_text(json.dumps(job))
            t0, marks = time.monotonic(), []
            try:
                res = A.runner(job, d, lambda m: marks.append([round(time.monotonic() - t0, 1), m[:140]]))
                outcome = {"status": "succeeded", "file": res.get("file"), "checks": len(res.get("checks") or [])}
            except SystemExit as e:
                outcome = {"status": "failed", "message": str(e)[:200]}
            rec = {"selection": name, "load_processes": a.load, "cpu_count": os.cpu_count(),
                   "limit_seconds": settings.JOB_TIMEOUT, "seconds": round(time.monotonic() - t0, 1), **outcome,
                   "log": marks}
            results.append(rec)
            print(name, a.load, rec["status"], rec["seconds"], flush=True)
    finally:
        for p in hogs:
            p.kill()
    out.mkdir(parents=True, exist_ok=True)
    (out / f"timing_load{a.load}.json").write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
