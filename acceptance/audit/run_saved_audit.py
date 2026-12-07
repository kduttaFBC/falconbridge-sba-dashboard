"""Acceptance: every Excel audit download of SAVED analyses, through the real route, recalculated in LibreOffice.

Saved analyses tested:
  * copies of the analyst's existing saved analyses (source app_data given as argument; read only - copied into a
    temporary application-data folder, never written);
  * new schema-2 analyses saved now, as the save route does (AN.compute -> SV.save), under several horizons and both
    releases.
For each analysis and each section: HTTP status, README release / AsOfDate / source verification, then a LibreOffice
recalculation with every Calc check counted (FAIL must be 0). The saved records are compared before and after
(byte-identical: never rewritten).

    python acceptance/audit/run_saved_audit.py <output folder> [<app_data with analyses/ and jobs/ to copy>]
"""
import collections
import hashlib
import os
import shutil
import sys
import tempfile
import time

src_app_data = sys.argv[2] if len(sys.argv) > 2 else None
tmp = tempfile.mkdtemp(prefix="fbx_saved_audit_")
if src_app_data:
    for sub in ("analyses", "jobs"):
        if os.path.isdir(os.path.join(src_app_data, sub)):
            shutil.copytree(os.path.join(src_app_data, sub), os.path.join(tmp, sub))
os.environ["FBX_APP_DATA"] = tmp
os.environ.setdefault("FBX_MEMORY_LIMIT_MB", "0")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fastapi.testclient import TestClient        # noqa: E402
from openpyxl import load_workbook               # noqa: E402

from run_audit_matrix import recalc              # noqa: E402
from webapp import analysis as AN                # noqa: E402
from webapp import app as A                      # noqa: E402
from webapp import audit_export as AX            # noqa: E402
from webapp import generator_bridge as GB        # noqa: E402
from webapp import saved as SV                   # noqa: E402
from webapp import settings                      # noqa: E402

NEW = [("20260930", ("Bank of Hope", "CA", "26610"), None),
       ("20260930", ("Glacier Bank", "MT", "30788"), ("10y", None, None)),
       ("20260930", ("Shoreham Bank", "RI", "27417"), ("custom", "2006-10-01", "2012-09-30")),
       ("20260630", ("FinWise Bank", "UT", "35323"), None),
       ("20260930", ("Grasshopper Bank National Association", "NY", "59113"), ("fy2000", None, None)),
       ("20260930", ("US Metro Bank", "CA", "58310"), ("5y", None, None))]


def digest(aid):
    return hashlib.sha256((SV.DIR / aid / "analysis.json").read_bytes()).hexdigest()


def main(out):
    os.makedirs(os.path.join(out, "csv"), exist_ok=True)
    client = TestClient(A.app)
    for period, bank, h in NEW:
        hz = AN.horizon(period, *h) if h else None
        SV.save(settings.LOCAL_USER, AN.compute(period, GB.resolve(period, *bank), 350000, hz), "0" * 32, "both",
                {"kind": hz["kind"]} if hz else None)
    ids = sorted(p.name for p in SV.DIR.iterdir())
    before = {i: digest(i) for i in ids}
    total, refused = collections.Counter(), []
    for aid in ids:
        a = SV.load(aid)
        c = a["criteria"]
        tag = f"{aid[:8]} {c['period']} {c['bank_name'][:30]} {SV.basis_of(a)['horizon']['label']}" + \
              (" [legacy]" if not a.get("basis") else "")
        for section in AX.SECTIONS:
            t = time.time()
            r = client.get(f"/analyses/{aid}/audit.xlsx?section={section}")
            if r.status_code != 200:
                refused.append((tag, section, r.status_code, r.text[:200]))
                print(f"{tag:70} {section:12} HTTP {r.status_code}: {r.text[:160]}", flush=True)
                continue
            path = os.path.join(out, f"{aid[:8]}_{section}.xlsx")
            with open(path, "wb") as f:
                f.write(r.content)
            rd = {x[0]: (x[1] if len(x) > 1 else None)
                  for x in load_workbook(path, read_only=True)["README"].iter_rows(values_only=True) if x and x[0]}
            assert rd["SBA FOIA release"].startswith(c["period"]), rd["SBA FOIA release"]
            cnt, bad = recalc(out, path)
            total.update(cnt)
            src = rd["Source of application values"].split("; ", 1)[1][:90]
            print(f"{tag:70} {section:12} {time.time() - t:6.1f}s {dict(cnt)} | {src}", flush=True)
            for b in bad[:5]:
                print("    NOT PASS:", b, flush=True)
    changed = [i for i in ids if digest(i) != before[i]]
    print("TOTAL", dict(total), "| analyses", len(ids), "| refused", len(refused), "| saved records changed", changed)


if __name__ == "__main__":
    main(sys.argv[1])
