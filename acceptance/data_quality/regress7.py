"""Step 7 regression: saved analyses (capture7.py) against the independent oracle, the Step 6 dashboard payloads and
their own records.

  python acceptance/data_quality/regress7.py --runs x_saved_a x_saved_b x_saved_c --into x_saved

Per selection (12 lenders x 2 releases x 2 thresholds x {Full history + 7 windows} = 384):
  - empty window (oracle: no loan approved in it)  <=>  refused with 400 "Not saved", and no record written;
  - saved: integrity check passes, reopening answers 200 and shows the saved window, the recorded basis carries the
    oracle's window, the release's reporting date and source-file hashes, the threshold and the current versions;
    the Excel job carries the same resolved window (Full history: no horizon);
  - saved figures == the Step 6 dashboard payload for the same selection (w_hz / w_full), leaf for leaf;
  - horizon selections: saved figures and saved-window membership vs the independent oracle (regress4.horizon).
"""
import argparse
import gzip
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))
import regress4 as R4  # noqa: E402

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--into", required=True)
    a = ap.parse_args()
    from webapp import analysis as AN
    current = json.loads(json.dumps(AN.current_versions()))
    orc = {rel: R4.load(HERE / "oracle_horizon" / f"{rel}.json.gz") for rel in ("20260630", "20260930")}
    as_of = {"20260630": "2026-06-30", "20260930": "2026-09-30"}
    rep = {"selections": 0, "saved": 0, "refused_empty": 0, "problems": [], "payload_leaves": 0,
           "payload_differences": [], "records_written": 0}
    hz_dir, full_dir = HERE / "runs" / (a.into + "_hz"), HERE / "runs" / (a.into + "_full")
    for d in (hz_dir, full_dir):
        shutil.rmtree(d, ignore_errors=True)
        (d / "payloads").mkdir(parents=True)
        (d / "membership").mkdir(parents=True)
    for run in a.runs:
        base = HERE / "runs" / run
        idx = json.loads((base / "index.json").read_text())["saved"]
        adir = base / "app_data" / "analyses"
        rep["records_written"] += len(list(adir.iterdir())) if adir.is_dir() else 0
        for tag, r in idx.items():
            rep["selections"] += 1
            rel, rest = tag.split("_", 1)
            import re
            m = re.match(r"(.+)_(\d+)_(5y|10y|20y|fy2000|custom_2006_2012|boundary_day|pre_fy2000)$", rest)
            if m:
                slug, t, wk = m.group(1), int(m.group(2)), m.group(3)
            else:
                slug, t = rest.rsplit("_", 1)
                t, wk = int(t), "full"
            problems = []
            if wk == "full":
                empty, window = False, None
            else:
                empty = orc[rel]["lenders"][f"{slug}_{t}_{wk}"]["in_horizon"] == 0
                window = list(orc[rel]["windows"][wk])
            if empty:
                if not (r["status"] == "refused" and r["http"] == 400 and "Not saved" in r.get("message", "")):
                    problems.append(f"empty window not refused: {r['status']} {r.get('http')}")
                else:
                    rep["refused_empty"] += 1
            else:
                if r["status"] != "saved":
                    problems.append(f"not saved: {r['status']} {r.get('http')} {r.get('message', '')[:120]}")
                else:
                    rep["saved"] += 1
                    jh = r["job_params"].get("horizon") or {}
                    checks = {
                        "integrity": r["integrity"] == [],
                        "reopen 200": r["reopen"] == 200,
                        "reopen shows the saved window": r["reopen_shows_window"],
                        "basis window = oracle window": r["basis_window"] == window,
                        "basis kind": r["basis_kind"] == ("full" if wk == "full" else
                                                          "custom" if wk in ("custom_2006_2012", "boundary_day",
                                                                             "pre_fy2000") else wk),
                        "basis reporting date": r["basis_as_of"] == as_of[rel],
                        "basis threshold": r["basis_threshold"] == t,
                        "basis source files hashed": len(r["basis_files"]) == 4 and all(
                            isinstance(x, str) and len(x) == 64 for x in r["basis_files"]),
                        "basis versions = current": r["basis_versions"] == current,
                        "job window = saved window": (jh == {"kind": "full"}) if wk == "full" else
                        ([jh.get("resolved", {}).get("start"), jh.get("resolved", {}).get("end")] == window),
                        "job release and threshold": r["job_params"]["period"] == rel and r["job_params"]["threshold"] == t,
                    }
                    problems += [k for k, ok in checks.items() if not ok]
                    ref = HERE / "runs" / ("w_full" if wk == "full" else "w_hz") / "payloads" / f"{tag}.json.gz"
                    mine = base / "payloads" / f"{tag}.json.gz"
                    x, y = R4.load(mine), R4.load(ref)
                    rep["payload_leaves"] += len(y)
                    diff = [k for k in set(x) | set(y) if not R4.same(x.get(k, "<absent>"), y.get(k, "<absent>"))]
                    for k in sorted(diff)[:5]:
                        rep["payload_differences"].append({"tag": tag, "path": k, "saved": x.get(k, "<absent>"),
                                                           "step6": y.get(k, "<absent>")})
                    if diff:
                        problems.append(f"{len(diff)} payload leaves differ from Step 6")
                    dst = full_dir if wk == "full" else hz_dir
                    shutil.copy(mine, dst / "payloads" / mine.name)
                    shutil.copy(base / "membership" / mine.name, dst / "membership" / mine.name)
            if problems:
                rep["problems"].append({"tag": tag, "problems": problems})
    rep["records_written_equals_saved"] = rep["records_written"] == rep["saved"]
    oracle = R4.horizon(a.into + "_hz")
    rep["oracle"] = {k: (len(v) if isinstance(v, list) else v) for k, v in oracle.items() if k != "windows_checked"}
    rep["oracle_differences"] = oracle["differences"][:20] + oracle["membership_differences"][:20]
    out = HERE / "reports" / f"step7_saved_{a.into}.json"
    out.write_text(json.dumps(rep, indent=1, default=str))
    print(json.dumps({k: v for k, v in rep.items() if k not in ("payload_differences", "oracle_differences")}, indent=1,
                     default=str)[:3000])


if __name__ == "__main__":
    main()
