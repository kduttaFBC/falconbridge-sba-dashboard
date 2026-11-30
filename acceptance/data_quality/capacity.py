"""Hosted capacity assessment (release preparation; read-only for project data, nothing deployed).

  python acceptance/data_quality/capacity.py web      # web process: cold data-quality cache, then large dashboards
  python acceptance/data_quality/capacity.py worker   # job worker: peak memory and time per selection

Hosted plan (deploy/render.yaml): 1 CPU / 2 GB, FBX_JOB_TIMEOUT=300. The web process and the job worker share it.
web    : a fresh process with the cache folder redirected to a temporary copy holding the lender-directory and benchmark
         caches (present on the hosted disk) but NOT the data-quality caches (built on first use after this release),
         i.e. the first requests after deploying the release candidate. Peak RSS and time after each step.
worker : `python -m webapp.worker <job dir>` (the exact process the web app starts), under /usr/bin/time -l, unloaded and
         one at a time, with an isolated application data folder. Peak RSS and wall time.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = HERE / "runs" / "capacity"
WF = ("Wells Fargo Bank National Association", "SD", "3511")
SEL = [("20260630", "usmetro_full", ("US Metro Bank", "CA", "58310"), ("full",)),
       ("20260630", "bankofhope_full", ("Bank of Hope", "CA", "26610"), ("full",)),
       ("20260630", "wellsfargo_20y", WF, ("20y",)),
       ("20260630", "wellsfargo_fy2000", WF, ("fy2000",)),
       ("20260630", "wellsfargo_full", WF, ("full",)),
       ("20260930", "wellsfargo_full", WF, ("full",))]


def rss_mb():
    import resource
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6, 1)      # macOS: bytes


def web():
    sys.path.insert(0, str(ROOT))
    tmp = Path(tempfile.mkdtemp(prefix="fbx_capacity_"))
    os.environ["FBX_APP_DATA"] = str(tmp / "app_data")
    from webapp import generator_bridge  # noqa: F401  (puts bank_workbook_generator on the path)
    import config as C                                                   # bank_workbook_generator/config.py
    cache = tmp / "cache"
    cache.mkdir()
    for f in C.CACHE_DIR.glob("*.json"):
        if f.name.startswith(("benchmark_", "lender_directory_")):
            shutil.copy(f, cache / f.name)
    C.CACHE_DIR = cache
    from webapp import analysis as AN
    from webapp import generator_bridge as GB
    out, t0 = [], time.time()
    steps = [("20260630", ("US Metro Bank", "CA", "58310"), ("full",), "first dashboard, cold data-quality cache"),
             ("20260630", WF, ("full",), "Wells Fargo Full history dashboard"),
             ("20260630", WF, ("5y",), "Wells Fargo Last 5 years dashboard"),
             ("20260930", WF, ("full",), "second release: cold data-quality cache + Wells Fargo Full history")]
    for p, (n, s, c), spec, what in steps:
        t = time.time()
        sel = GB.resolve(p, n, s, c, None)
        AN.compute(p, sel, 350000, AN.horizon(p, *spec))
        out.append({"step": what, "seconds": round(time.time() - t, 1), "peak_rss_mb": rss_mb()})
        print(out[-1], flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "web.json").write_text(json.dumps({"steps": out, "total_seconds": round(time.time() - t0, 1),
                                              "cache_dq_files_built": sorted(x.name for x in cache.glob("data_quality*"))},
                                             indent=1))
    shutil.rmtree(tmp, ignore_errors=True)


def worker():
    sys.path.insert(0, str(ROOT))
    tmp = Path(tempfile.mkdtemp(prefix="fbx_capacity_jobs_"))
    os.environ["FBX_APP_DATA"] = str(tmp / "app_data")
    from webapp import analysis as AN
    from webapp import app as A
    res = []
    for i, (p, name, (n, s, c), spec) in enumerate(SEL):
        h = AN.horizon(p, *spec)
        d = tmp / "app_data" / "jobs" / f"{i:032x}"
        d.mkdir(parents=True)
        (d / "job.json").write_text(json.dumps({"id": d.name, "owner": "capacity", "params": {
            "period": p, "bank_name": n, "bank_state": s, "cert": c, "location_ids": None, "threshold": 350000,
            "horizon": A.job_horizon(h)}}))
        env = dict(os.environ, PYTHONUNBUFFERED="1")
        t = time.time()
        r = subprocess.run(["/usr/bin/time", "-l", sys.executable, "-m", "webapp.worker", str(d)], cwd=ROOT, env=env,
                           capture_output=True, text=True)
        m = re.search(r"(\d+)\s+maximum resident set size", r.stderr)
        rec = {"release": p, "selection": name, "exit": r.returncode, "seconds": round(time.time() - t, 1),
               "peak_rss_mb": round(int(m.group(1)) / 1e6, 1) if m else None,
               "workbook_mb": round(sum(x.stat().st_size for x in d.glob("*.xlsx")) / 1e6, 1)}
        res.append(rec)
        print(rec, flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "worker.json").write_text(json.dumps(res, indent=1))
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    {"web": web, "worker": worker}[sys.argv[1]]()
