"""Acceptance: the exact loan-age figures AS THE APPLICATION SERVES THEM match FalconBridge's workbook tabs
CumPrepay_by_LoanAge / CumChgOff_by_LoanAge cell by cell: the Total and vintage rows from the dashboard page's payload
(the card's By vintage view), the industry rows from the By industry endpoint (one request per measure), in the
workbook's industry row order. Complements validate_workbook.py (calculation module and CSV path).

Usage: python acceptance/exact_age/validate_workbook_app.py WORKBOOK.xlsx PERIOD BANK_NAME STATE CERT [HORIZON]
Reads the workbook's stored values; writes nothing. Exit 1 on any difference above 1e-12 or any order difference."""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("FBX_APP_DATA", tempfile.mkdtemp())
from fastapi.testclient import TestClient                     # noqa: E402
from openpyxl import load_workbook                             # noqa: E402
from validate_workbook import tables                           # noqa: E402
from webapp import analysis as AN, app as A, settings          # noqa: E402

settings.APPROVED_METHODOLOGY = True


def main(argv):
    wbp, period, name, state, cert = argv[:5]
    kind = argv[5] if len(argv) > 5 else "full"
    c = TestClient(A.app)
    q = dict(period=period, name=name, state=state, cert=cert, threshold="350,000", horizon=kind)
    t = c.get("/dashboard", params=dict(q, tab="benchmark")).text
    m = re.search(r'<script id="payload" type="application/json">(.*?)</script>', t, re.S)
    assert json.loads(m.group(1).replace("<\\/", "</"))[AN.EXACT_KEY]["deferred"]   # the page carries no figures
    r = c.get("/dashboard/exact-loan-age/section", params=q)           # what the card fetches when opened
    assert r.status_code == 200, r.text[:300]
    x = r.json()
    total = x["lender"]["total"]
    vint = {str(v["year"]): v for v in x["lender"]["vintage"]}
    ind = {}
    for meas in ("cum_prepay", "cum_default", "cum_gross_co", "cpr", "cdr"):
        r = c.get("/dashboard/exact-loan-age/industries", params=dict(q, m=meas))
        assert r.status_code == 200, r.text[:300]
        ind[meas] = r.json()["rows"]
    wb = load_workbook(wbp, read_only=True, data_only=True)
    n = bad = 0
    worst = 0.0
    for sheet in ("CumPrepay_by_LoanAge", "CumChgOff_by_LoanAge"):
        for title, measure, group, ages, body in tables(wb[sheet]):
            tn = tb = 0
            if group == "industry":
                order = [r[0] for r in body if r[0] != "Total"]
                app_order = [r["name"] for r in ind[measure]]
                tn += 1
                if order != app_order:
                    tb += 1
                    print(f"  ORDER {sheet} | {title[:50]}: workbook {order[:3]}... application {app_order[:3]}...")
                byname = {r["name"]: r for r in ind[measure]}
            for r in body:
                key = r[0]
                if key == "Total":
                    g = {"loans": total["loans"], "orig": total["orig"],
                         "vals": {a["age"]: a[measure] for a in total["ages"]}}
                elif group == "vintage":
                    v = vint.get(str(key))
                    g = None if v is None else {"loans": v["loans"], "orig": v["orig"],
                                                "vals": {a["age"]: a[measure] for a in v["ages"]}}
                else:
                    v = byname.get(key)
                    g = None if v is None else {"loans": v["loans"], "orig": v["orig"],
                                                "vals": {k + 1: y for k, y in enumerate(v["v"])}}
                if g is None:
                    g = {"loans": 0, "orig": 0.0, "vals": {}}
                checks = [(r[1], g["loans"], "# Loans"), (r[2], g["orig"], "Orig")]
                for j, a in enumerate(ages):
                    if j < 3 or a in (None, ""):
                        continue
                    checks.append((r[j], g["vals"].get(int(a)), f"age {a}"))
                for wv, mv, what in checks:
                    tn += 1
                    wnum = isinstance(wv, (int, float)) and not isinstance(wv, bool)
                    if wnum and mv is not None:
                        d = abs(wv - mv) / (1 if what != "Orig" else max(1.0, abs(wv)))
                        worst = max(worst, d)
                        if d > 1e-12:
                            tb += 1
                            if tb <= 3:
                                print(f"  DIFF {sheet} | {title[:50]} | {key} | {what}: workbook {wv} app {mv}")
                    elif wnum or mv is not None:
                        if not (mv == 0 and wv in (None, "")):
                            tb += 1
                            if tb <= 3:
                                print(f"  DIFF {sheet} | {title[:50]} | {key} | {what}: workbook {wv!r} app {mv!r}")
            print(f"{sheet} | {title} | rows {len(body)} | checks {tn} | differences {tb}")
            n += tn
            bad += tb
    print(f"TOTAL checks {n} (cells and industry order), differences {bad}, largest relative difference {worst:.2e}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
