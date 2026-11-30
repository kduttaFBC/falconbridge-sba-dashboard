"""Step 7 acceptance: saved analyses through the web application's own routes, for the whole oracle matrix.

  python acceptance/data_quality/capture7.py --label x_saved [--only slug ...]

For every lender x release x threshold x window of oracle_horizon.py (and Full history):
  1. POST /analyses (the Save analysis button's request, with the page's pinned window), into an ISOLATED application
     data folder runs/<label>/app_data (never the preview or operational folder). Workbook jobs are recorded but not run
     here (generation of the saved jobs is capture6.py --from-saved).
  2. GET /analyses/<id> (reopen) - must answer 200 with the saved window.
  3. The saved record: its basis (window, release files, threshold, versions) and its Excel job's window.
  4. Dumps the SAVED payload (flattened, capture.py format) and the membership of the saved window, so regress4.py
     compares the saved figures with the independent oracle, and regress7.py with the Step 6 dashboard payloads.
Empty windows must be refused (400) and nothing saved.
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args()
    out = HERE / "runs" / a.label
    out.mkdir(parents=True, exist_ok=True)
    os.environ["FBX_APP_DATA"] = str(out / "app_data")          # isolated; set before the application is imported
    import capture as CP
    from fastapi.testclient import TestClient
    from webapp import analysis as AN
    from webapp import app as A
    from webapp import generator_bridge as GB
    from webapp import saved as SV
    from webapp import settings
    assert settings.APP_DATA_DIR == (out / "app_data").resolve()
    for op in settings.OPERATIONAL_APP_DATA:
        assert op != settings.APP_DATA_DIR and op not in settings.APP_DATA_DIR.parents

    class Hold:                                                # jobs are recorded, not generated, in this run
        def put(self, job_id):
            pass
    A.jobs.q = Hold()
    client = TestClient(A.app)
    tok = A.FORM_TOKEN
    (out / "provenance.json").write_text(json.dumps(CP.provenance(), indent=1))
    idx_path = out / "index.json"
    index = json.loads(idx_path.read_text()) if idx_path.exists() else {"saved": {}}
    windows = {"full": ("full",), **CP.HORIZONS}
    for slug, name, state, cert in CP.LENDERS:
        if a.only and slug not in a.only:
            continue
        for p in CP.RELEASES:
            sel = GB.resolve(p, name, state, cert or None, None)
            ext, _ = AN.bank_data(p, sel)
            for hk, spec in windows.items():
                h = AN.horizon(p, *spec)
                rows_h = GB.HZ.select(ext["rows"], h)
                for t in CP.THRESHOLDS:
                    tag = f"{p}_{slug}_{t}" if hk == "full" else f"{p}_{slug}_{t}_{hk}"
                    if index["saved"].get(tag, {}).get("status") in ("saved", "refused"):
                        continue
                    form = {"token": tok, "period": p, "name": name, "state": state, "cert": cert or "",
                            "threshold": str(t)}
                    if h["filter"]:
                        form["horizon"] = h["kind"]
                        if h["kind"] == "custom":
                            form.update(hstart=h["start"], hend=h["end"])
                        else:
                            form["hpin"] = f"{h['start']}..{h['end']}"
                    t0 = time.time()
                    r = client.post("/analyses", data=form, follow_redirects=False)
                    rec = {"tag": tag, "window": [h["start"], h["end"]] if h["filter"] else None,
                           "in_window": len(rows_h), "http": r.status_code, "seconds": round(time.time() - t0, 1)}
                    if r.status_code != 303:
                        msg = " ".join(re.sub(r"<[^>]+>", " ", r.text).split())
                        m = re.search(r"(Not saved:.*?|Analysis horizon not valid:.*?)(?: Nothing was saved\.|$)", msg)
                        rec.update(status="refused" if r.status_code == 400 else "error",
                                   message=(m.group(0) if m else msg)[:400])
                    else:
                        aid = r.headers["location"].rsplit("/", 1)[1]
                        x = SV.load(aid)
                        b = x["basis"]
                        job = A.jobs.load(x["job_id"])
                        reopen = client.get(f"/analyses/{aid}")
                        rec.update(status="saved", id=aid, job=x["job_id"], job_params=job["params"],
                                   basis_window=[b["horizon"]["start"], b["horizon"]["end"]] if b["horizon"]["filter"]
                                   else None, basis_kind=b["horizon"]["kind"], basis_as_of=b["release"]["as_of"],
                                   basis_threshold=b["threshold"], basis_files=[f["sha256"] for f in b["release"]["files"]],
                                   basis_versions=b["versions"], integrity=SV.integrity(x, job),
                                   reopen=reopen.status_code,
                                   reopen_shows_window=(not h["filter"]) or
                                   f"loans approved {h['start']} to {h['end']}" in reopen.text)
                        CP.dump(out / "payloads" / f"{tag}.json.gz", CP.flatten(x["payload"]))
                        CP.dump(out / "membership" / f"{tag}.json.gz", CP.membership(rows_h, t))
                    index["saved"][tag] = rec
                    print(tag, rec["status"], rec["http"], rec["seconds"], flush=True)
                idx_path.write_text(json.dumps(index, indent=1, default=str))


if __name__ == "__main__":
    main()
