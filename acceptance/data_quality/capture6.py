"""Step 6 workbook matrix, generated through the web application's job worker (webapp.worker.generate_job), so the
job path - horizon passed through, resolved again, and checked on the finished workbook - is exercised for every file.

  python acceptance/data_quality/capture6.py --label w_wb_hz --mode horizon --workers 6
  python acceptance/data_quality/capture6.py --label w_wb_full --mode full --workers 6

horizon  12 lenders x 7 windows (oracle_horizon.py) at 2026-09-30 / $350,000 and 2026-06-30 / $1,250,000
full     the Step 3 workbook matrix (Full history, no horizon field in the job: the default)
Each workbook is recalculated headless in LibreOffice (own profile per process; the 60-minute limit is unchanged -
a timeout is recorded, never worked around). Extracts: formulas, recalculated values, check outcomes (capture.py) and
the FOIA rows' (ApprovalDate, FirstDisbursementDate, GrossApproval, SBAGuaranteedApproval, LoanStatus) multiset for
the independent membership comparison in regress6.py.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
os.environ.setdefault("FBX_APP_DATA", str(ROOT / "app_data"))
LIMIT = 3600                                                   # LibreOffice limit, unchanged by direction (O-1)


def foia_rows(path):
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True)
    ws = wb["FOIA"]
    it = ws.iter_rows(values_only=True)
    head = list(next(it))
    ix = [head.index(k) for k in ("ApprovalDate", "FirstDisbursementDate", "GrossApproval", "SBAGuaranteedApproval",
                                  "LoanStatus")]
    out = []
    for r in it:
        if r[0] is None:
            continue
        a, f_, g, s_, st = (r[i] for i in ix)
        out.append("|".join((a.date().isoformat() if hasattr(a, "date") else str(a),
                             f_.date().isoformat() if hasattr(f_, "date") else str(f_),
                             f"{float(g or 0):.2f}", f"{float(s_ or 0):.2f}", str(st or "").strip())))
    wb.close()
    return sorted(out)


def recalc(gen, outdir):
    outdir.mkdir(parents=True, exist_ok=True)
    prof = HERE / "runs" / ".lo_profiles" / str(os.getpid())
    t0 = time.time()
    try:
        subprocess.run(["/opt/homebrew/bin/soffice", f"-env:UserInstallation=file://{prof}", "--headless", "--calc",
                        "--convert-to", "xlsx", "--outdir", str(outdir), str(gen)], capture_output=True, timeout=LIMIT)
    except subprocess.TimeoutExpired:
        subprocess.run(["pkill", "-f", f"UserInstallation=file://{prof}"], capture_output=True)
        return None, round(time.time() - t0, 1), "timeout"
    p = outdir / Path(gen).name
    return (p if p.exists() else None), round(time.time() - t0, 1), None


def run(task):
    import capture as CP
    from webapp import worker as W
    out, tag, params, skip_recalc = Path(task["out"]), task["tag"], task["params"], task.get("skip_recalc")
    rec = {"tag": tag, "params": params}
    gdir = out / "workbooks" / "generated" / tag
    t0 = time.time()
    try:
        res = W.generate_job(params, gdir, lambda *_: None)
    except SystemExit as e:
        rec.update(status="refused", message=str(e.code if e.code is not None else e), gen_seconds=round(time.time() - t0, 1))
        return rec
    except Exception as e:                                     # noqa: BLE001 - recorded as a defect, never hidden
        rec.update(status="error", message=f"{type(e).__name__}: {e}")
        return rec
    path = gdir / res["file"]
    rec.update(status="generated", file=str(path), gen_seconds=round(time.time() - t0, 1), sha256=res["sha256"],
               job_checks=[[c, ok, d] for c, ok, d in res["checks"]], horizon=res["horizon"],
               validation_sheet_checks=res["validation_sheet_checks"])
    CP.dump(out / "foia_rows" / f"{tag}.json.gz", foia_rows(path))
    if skip_recalc:
        rec.update(recalc="skipped: " + skip_recalc)
        CP.dump(out / "workbook_extract" / f"{tag}.json.gz", CP.extract_workbook(path, None))
        return rec
    rpath, secs, err = recalc(path, out / "workbooks" / "recalc" / tag)
    rec.update(recalc_file=str(rpath) if rpath else None, recalc_seconds=secs, recalc_error=err)
    ext = CP.extract_workbook(path, rpath)
    CP.dump(out / "workbook_extract" / f"{tag}.json.gz", ext)
    oc = {}
    for c in ext["checks"].values():
        k = c["outcome"].split("(")[0]
        oc[k] = oc.get(k, 0) + 1
    rec.update(check_outcomes=oc, reported_summary=ext["summary"], foia_errors=ext["foia_errors"])
    return rec


def saved_tasks(runs, out):
    """Step 7: the Excel jobs recorded by saved analyses (capture7.py), generated with exactly their recorded params.
    Scope: release 2026-09-30, $350,000, every lender and window (Wells Fargo 20y / FY2000: not recalculable within the
    unchanged 60-minute LibreOffice limit, O-1 - excluded here, covered by Step 6's job and oracle checks)."""
    out_t = []
    for run in runs:
        idx = json.loads((HERE / "runs" / run / "index.json").read_text())["saved"]
        for tag, r in idx.items():
            if r["status"] != "saved" or not tag.startswith("20260930_") or "_350000" not in tag:
                continue
            if tag in ("20260930_wellsfargo_350000_20y", "20260930_wellsfargo_350000_fy2000",
                       "20260930_wellsfargo_350000"):
                continue
            out_t.append({"out": str(out), "tag": tag, "params": r["job_params"], "size": 0, "saved": r["id"]})
    return out_t


def tasks(mode, out):
    import capture as CP
    from webapp import analysis as AN
    from webapp import app as A
    size = {}
    for rel in ("20260930", "20260630"):
        try:
            import gzip
            o = json.load(gzip.open(HERE / "oracle_horizon" / f"{rel}.json.gz", "rt"))
            for k, v in o["lenders"].items():
                size[(rel, k)] = v["in_horizon"]
        except FileNotFoundError:
            pass
    out_t = []
    for slug, name, state, cert in CP.LENDERS:
        if mode == "horizon":
            for rel, t in (("20260930", 350000), ("20260630", 1250000)):
                for hk, spec in CP.HORIZONS.items():
                    h = AN.horizon(rel, *spec)
                    params = {"period": rel, "bank_name": name, "bank_state": state, "cert": cert or None,
                              "location_ids": None, "threshold": t, "horizon": A.job_horizon(h)}
                    out_t.append({"out": str(out), "tag": f"{rel}_{slug}_{t}_{hk}", "params": params,
                                  "size": size.get((rel, f"{slug}_{t}_{hk}"), 0)})
        else:
            for rel in ("20260630", "20260930"):
                for t in (350000, 1250000):
                    if not ((rel == "20260930" and t == 350000) or slug in CP.WB_ALL_COMBOS):
                        continue
                    params = {"period": rel, "bank_name": name, "bank_state": state, "cert": cert or None,
                              "location_ids": None, "threshold": t}          # no horizon field: the default
                    out_t.append({"out": str(out), "tag": f"{rel}_{slug}_{t}", "params": params,
                                  "size": 10 ** 6 if slug == "bankofhope" else 0,
                                  "skip_recalc": "Wells Fargo Full history exceeds the unchanged 60-minute LibreOffice "
                                                 "limit (O-1)" if slug == "wellsfargo" else None})
    return sorted(out_t, key=lambda x: -x["size"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--mode", choices=("horizon", "full", "saved"), required=True)
    ap.add_argument("--from-saved", nargs="*", default=[])
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args()
    import capture as CP
    out = HERE / "runs" / a.label
    out.mkdir(parents=True, exist_ok=True)
    (out / "provenance.json").write_text(json.dumps(CP.provenance(), indent=1))
    idx_path = out / "index.json"
    index = json.loads(idx_path.read_text()) if idx_path.exists() else {"payloads": {}, "workbooks": {}}
    todo = [t for t in (saved_tasks(a.from_saved, out) if a.mode == "saved" else tasks(a.mode, out)) if (not a.only or any(f"_{s}_" in t["tag"] for s in a.only))
            and index["workbooks"].get(t["tag"], {}).get("status") not in ("generated", "refused")]
    print(f"{len(todo)} workbooks", flush=True)
    t0 = time.time()
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(run, t): t["tag"] for t in todo}
        for f in as_completed(futs):
            try:
                rec = f.result()
            except Exception as e:                             # noqa: BLE001
                rec = {"tag": futs[f], "status": "error", "message": f"{type(e).__name__}: {e}"}
            index["workbooks"][rec["tag"]] = rec
            idx_path.write_text(json.dumps(index, indent=1, default=str))
            print(f"[{round(time.time() - t0)}s] {rec['tag']} {rec['status']} "
                  f"{rec.get('check_outcomes') or rec.get('message', '')[:90]} recalc {rec.get('recalc_seconds')}",
                  flush=True)


if __name__ == "__main__":
    main()
