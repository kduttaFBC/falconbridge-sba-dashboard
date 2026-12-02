"""Step 6: the analysis horizon in the Excel workbook and the generation jobs.

Structure and Python-side values only (no spreadsheet recalculation here); the recalculated matrix against the
independent oracle and the dashboard is acceptance/data_quality/regress6.py."""
import os
import tempfile
from datetime import date, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("FBX_APP_DATA", tempfile.mkdtemp(prefix="fbx_hzwb_test_"))
from openpyxl import load_workbook          # noqa: E402

from webapp import generator_bridge as GB   # noqa: E402

P = "20260930"
HAVE = (ROOT / "source_data" / P).exists()
pytestmark = pytest.mark.skipif(not HAVE, reason="release folder absent")
OUT = Path(tempfile.mkdtemp(prefix="fbx_hzwb_out_"))


def _gen(name, state, cert, horizon, threshold=350000):
    sel = GB.resolve(P, name, state, cert, None)
    d = OUT / f"{name[:8]}_{(horizon or {}).get('kind', 'none')}_{threshold}"
    return GB.generate(P, sel, d, "test", lambda *_: None, threshold=threshold, horizon=horizon)


@pytest.fixture(scope="module")
def gh5():
    return _gen("Grasshopper Bank National Association", "NY", None, {"kind": "5y"})


@pytest.fixture(scope="module")
def abc_custom():
    return _gen("American Bank of Commerce", "TX", "18609", {"kind": "custom", "start": "2006-10-01", "end": "2012-09-30"},
                threshold=1250000)


def _gi(wb):
    return {str(r[0]): r[1] for r in wb["Generation_Info"].iter_rows(min_row=3, max_col=2, values_only=True) if r[0]}


def _foia_approvals(wb):
    ws = wb["FOIA"]
    col = [c.value for c in ws[1]].index("ApprovalDate")
    return [r[col] for r in ws.iter_rows(min_row=2, values_only=True) if r[0] is not None]


def test_horizon_workbook_population_labels_and_sheet(gh5):
    out, info = gh5
    h = info["horizon"]
    assert out.name == "Grasshopper_Bank_National_Association_NY_20260930_HZ5y.xlsx"
    assert (h["kind"], h["start"], h["end"], h["as_of"]) == ("5y", "2021-10-01", "2026-09-30", "2026-09-30")
    wb = load_workbook(out, read_only=True)
    assert wb.sheetnames[-1] == "Analysis_Horizon"                              # appended last: positions unchanged
    appr = _foia_approvals(wb)
    assert len(appr) == info["rows"] and all(datetime(2021, 10, 1) <= a <= datetime(2026, 9, 30) for a in appr)
    gi = _gi(wb)
    assert gi["Analysis horizon: kind"] == "5y" and gi["Analysis horizon: approval window"] == "2021-10-01 to 2026-09-30"
    assert gi["Eligible loans written to FOIA tab"] == info["rows"]
    assert gi["Analysis horizon methodology"].startswith("hz-1.0")
    ps = wb["PerformanceSummary"]
    assert ps["K3"].value.startswith("Approved 2021-10-01 to 2026-09-30")
    assert ps["X3"].value.startswith("Approved 2021-10-01 to 2026-09-30 (FY2000 onward)")
    ta = wb["Threshold_Analysis"]
    assert ta["C8"].value.startswith("Selected period (loans approved 2021-10-01 to 2026-09-30)")
    notes = " ".join(str(c) for row in wb["Benchmark_Notes"].iter_rows(values_only=True) for c in row if c)
    assert "Analysis horizon (applies to every benchmark figure" in notes and "approved 2021-10-01 to 2026-09-30" in notes
    ah = wb["Analysis_Horizon"]
    assert (ah["B5"].value, ah["B6"].value.date(), ah["B7"].value.date(), ah["B8"].value.date()) == (
        "5y", date(2021, 10, 1), date(2026, 9, 30), date(2026, 9, 30))
    dq = [r for r in wb["Data_Quality_Exceptions"].iter_rows(values_only=True) if r[0] == "Selected analysis population"]
    assert dq and "Last 5 years" in dq[0][1]


def test_horizon_workbook_matches_the_dashboard_disclosures(gh5):
    """Analysis_Horizon and the Validation expectations carry the dashboard's numbers (one implementation)."""
    from webapp import analysis as AN
    out, info = gh5
    sel = GB.resolve(P, "Grasshopper Bank National Association", "NY", None, None)
    pay = AN.compute(P, sel, 350000, AN.horizon(P, "5y"))
    hd = pay["horizon_disclosure"]
    assert info["horizon_disclosure"]["coverage"] == hd["coverage"]
    assert info["horizon_disclosure"]["undisbursed"] == hd["undisbursed"]
    assert info["horizon_disclosure"]["benchmark"] == hd["benchmark"]
    wb = load_workbook(out, read_only=True)
    ah = wb["Analysis_Horizon"]
    assert ah["B13"].value == pay["identity"]["in_horizon"] and ah["B12"].value == pay["identity"]["eligible"]
    assert (ah["B18"].value, ah["C18"].value) == (hd["undisbursed"]["loans"], hd["undisbursed"]["orig"])
    assert ah["B23"].value == pay["benchmark_population"]["industries"]
    rows = {r[1]: r[5] for r in wb["Validation"].iter_rows(min_row=6, values_only=True) if r[0]}
    assert rows["PerformanceSummary # of Loans Orig. (K6) = loans approved in the window"] == \
        pay["bank"]["full"]["total"]["total"]["loans"]
    sec = [r for r in wb["Validation"].iter_rows(min_row=6, values_only=True) if r[0] == "Analysis horizon (Step 6)"]
    assert len(sec) == 6 + len(hd["coverage"]["vintages"])                    # every vintage has a PS row here


def test_custom_window_partial_vintages_and_fy2000_basis(abc_custom):
    out, info = abc_custom
    assert out.name == "American_Bank_of_Commerce_TX_20260930_GT1250000_HZ20061001-20120930.xlsx"
    cov = info["horizon_disclosure"]["coverage"]["vintages"]
    assert any(v["partial"] for v in cov)                                       # approval boundary inside vintages
    assert sum(v["in_horizon"] for v in cov) == info["rows"]
    wb = load_workbook(out, read_only=True)
    ah = wb["Analysis_Horizon"]
    statuses = {r[6] for r in ah.iter_rows(min_row=28, values_only=True) if r[0] is not None and r[6]}
    assert "partial: approval boundary" in statuses
    assert wb["PerformanceSummary"]["AJ2"].value == "All SBA 7(a) - Standard (Bal > 1,250K)"


def test_full_history_default_has_no_horizon_sheet_and_keeps_its_name():
    out, info = _gen("Citizens Bank", "WI", "13055", None)
    out2, _ = _gen("Citizens Bank", "WI", "13055", {"kind": "full"})
    for o in (out, out2):
        assert o.name == "Citizens_Bank_WI_20260930.xlsx"
        wb = load_workbook(o, read_only=True)
        assert "Analysis_Horizon" not in wb.sheetnames
        gi = _gi(wb)
        assert gi["Analysis horizon: kind"] == "full" and "no approval-date filter" in gi["Analysis horizon: approval window"]
        assert not any(r[0] == "Analysis horizon (Step 6)" for r in wb["Validation"].iter_rows(min_row=6, values_only=True))
    assert info["rows"] == info["extract"]["eligible"]                          # every eligible loan
    assert info["extract"]["rows"] is None                                      # released before the template phases


@pytest.mark.parametrize("h,msg", [({"kind": "custom", "start": "2012-01-01", "end": "2006-01-01"}, "is after the end date"),
                                   ({"kind": "bogus"}, "Unknown analysis horizon"),
                                   ({"kind": "custom", "start": "1990-01-01", "end": "1990-06-30"}, "no eligible loan")])
def test_invalid_or_empty_horizon_is_refused_never_full_history(h, msg):
    d = OUT / f"refused_{h['kind']}_{h.get('start')}"
    with pytest.raises(SystemExit, match=msg):
        GB.generate(P, GB.resolve(P, "Grasshopper Bank National Association", "NY", None, None), d, "test",
                    lambda *_: None, horizon=h)
    assert not list(d.glob("*.xlsx"))


def test_worker_refuses_a_workbook_whose_horizon_differs():
    from webapp import worker as W
    req = {"kind": "5y", "start": None, "end": None,
           "resolved": {"start": "2021-10-01", "end": "2026-09-30", "as_of": "2026-09-30"}}
    good = {"kind": "5y", "start": "2021-10-01", "end": "2026-09-30", "as_of": "2026-09-30", "filter": True}
    sheet = {k: good[k] for k in ("kind", "start", "end", "as_of")}
    gi = {"Analysis horizon: kind": "5y"}
    assert W.horizon_mismatch(req, good, gi, sheet) == []
    full = {"kind": "full", "start": "1990-10-01", "end": "2026-09-30", "as_of": "2026-09-30", "filter": False}
    assert W.horizon_mismatch(req, full, {"Analysis horizon: kind": "full"}, None)            # silent revert caught
    assert W.horizon_mismatch(req, good, gi, None) == ["Analysis_Horizon sheet missing"]
    assert W.horizon_mismatch(req, dict(good, start="2021-07-01"), gi, dict(sheet, start="2021-07-01"))
    assert W.horizon_mismatch({"kind": "full"}, full, {"Analysis horizon: kind": "full"}, sheet)   # sheet in Full


def test_worker_job_path_preserves_the_horizon(monkeypatch, tmp_path):
    """The worker passes the job's horizon to the generator; if a generator ignored it, the job fails."""
    from webapp import worker as W
    params = {"period": P, "bank_name": "Grasshopper Bank National Association", "bank_state": "NY", "cert": None,
              "location_ids": None, "threshold": 350000,
              "horizon": {"kind": "5y", "start": None, "end": None, "label": "Last 5 years",
                          "resolved": {"start": "2021-10-01", "end": "2026-09-30", "as_of": "2026-09-30"}}}
    res = W.generate_job(params, tmp_path / "ok", lambda *_: None)
    assert res["horizon"]["kind"] == "5y" and res["file"].endswith("_HZ5y.xlsx")
    assert all(ok for _, ok, _ in res["checks"]), res["checks"]
    real = GB.generate
    monkeypatch.setattr(GB, "generate", lambda *a, **k: real(*a, **{**k, "horizon": None}))   # a regression
    with pytest.raises(SystemExit, match="does not match the selected horizon"):
        W.generate_job(params, tmp_path / "bad", lambda *_: None)


def test_routes_record_refuse_and_label_the_horizon():
    from fastapi.testclient import TestClient
    from webapp import app as A
    c = TestClient(A.app)
    base = {"period": P, "name": "Grasshopper Bank National Association", "state": "NY", "threshold": "350000"}
    t = c.get("/dashboard", params={**base, "horizon": "5y"}).text
    assert 'action="/jobs"' in t and "Generate Excel workbook ($350,000, Last 5 years)" in t
    assert 'name="horizon" value="5y"' in t and "Save analysis (Last 5 years)" in t      # Step 7: saving enabled
    t = c.get("/dashboard", params={**base, "horizon": "custom", "hstart": "1990-01-01", "hend": "1990-06-30"}).text
    assert 'title="No loans in the selected period"' in t and 'action="/jobs"' not in t
    form = {**base, "token": A.FORM_TOKEN}
    assert c.post("/jobs", data={**form, "horizon": "bogus"}).status_code == 400
    assert c.post("/jobs", data={**form, "horizon": "custom", "hstart": "2012-01-01", "hend": "2006-01-01"}).status_code == 400
    assert c.post("/analyses", data={**form, "horizon": "bogus"}).status_code == 400          # Step 7: invalid refused
    seen = []
    real = A.jobs.submit
    A.jobs.submit = lambda owner, params: seen.append(params) or {"id": "0" * 32}
    try:
        r = c.post("/jobs", data={**form, "horizon": "custom", "hstart": "2006-10-01", "hend": "2012-09-30"},
                   follow_redirects=False)
    finally:
        A.jobs.submit = real
    assert r.status_code == 303 and seen[0]["horizon"] == {
        "kind": "custom", "start": "2006-10-01", "end": "2012-09-30", "label": "Custom date range",
        "resolved": {"start": "2006-10-01", "end": "2012-09-30", "as_of": "2026-09-30"}}


def test_refined_horizon_observations():
    """Step 5 refinements: concise horizon line; portfolio age describes only the bands the selection occupies;
    Full history unchanged."""
    from webapp import analysis as AN
    sel = GB.resolve(P, "Bank of Hope", "CA", "26610", None)
    full = AN.compute(P, sel, 350000)["insights"]["groups"]["total"]["lines"]
    age_full = next(x["text"] for x in full if x["kind"] == "age")
    assert "in 2008 or earlier" in age_full and "selected period" not in age_full
    p5 = AN.compute(P, sel, 350000, AN.horizon(P, "5y"))
    lines = p5["insights"]["groups"]["total"]["lines"]
    hz_line = next(x["text"] for x in lines if x["label"] == "Analysis horizon")
    assert hz_line == ("Last 5 years: loans approved 2021-10-01 to 2026-09-30, performance observed through "
                       "2026-09-30 (see the notice above).")
    age = next(x["text"] for x in lines if x["kind"] == "age")
    assert "2008" not in age and "2022-2026" in age and "2021 or earlier" in age
    assert all(b["to"] >= 2021 for b in p5["seasoning"]["bands"]) and p5["seasoning"]["horizon"]
    port = next(x["text"] for x in lines if x["label"] == "Portfolio")
    assert "performance observed through" not in port                          # said once, in the horizon line
    pc = AN.compute(P, sel, 350000, AN.horizon(P, "custom", "2006-10-01", "2012-09-30"))
    age_c = next(x["text"] for x in pc["insights"]["groups"]["total"]["lines"] if x["kind"] == "age")
    assert "2022-2026" not in age_c and "2006-2008" in age_c


def test_benchmark_vintage_rows_run_to_the_reporting_year_for_any_window():
    """Step 6 defect found in the pilot: a window with no SBA loan disbursed in the latest years left those years out
    of Combined_Vintage, so the template's INDEX/MATCH vintage rows (and row 20) were #N/A."""
    from array import array
    B = GB.B
    pop = {"industries": ["X"], "ind": array("i", [0, 0]), "year": array("h", [2008, 2011]),
           "gross": array("q", [100, 200]), "co": array("q", [0, 0]), "flags": array("b", [0, 0]),
           "appr": array("i", [date(2007, 1, 1).toordinal(), date(2010, 1, 1).toordinal()])}
    data = {"rows": B.group(pop, 350000, GB.HZ.ordinal_window(GB.HZ.resolve("custom", date(2026, 9, 30), "2006-10-01",
                                                                             "2012-09-30")))}
    tabs = B.tables(data, ["X"], 2026)
    for sfx, _ in B.GROUPS:
        v = tabs[sfx]["vintage"]
        assert set(range(1999, 2027)) <= set(v) and v[2026][0] == 0 and B.DX in v
