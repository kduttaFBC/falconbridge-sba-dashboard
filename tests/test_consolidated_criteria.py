"""Consolidated selection criteria (client approval 2026-12-14, MASTER_EXECUTION_PLAN §9.12).

1. The release loan-table SBA sources (webapp/sba_sources.py) reproduce, under the earlier criteria, the release sources
   they replace exactly: benchmark groups (every grouped row and the definition gaps), prepayment grids (every
   industry), static pool grid (every cell).
2. One population rule for lender and SBA: the dict-row filter (horizon.criteria_ok) and the loan-table filter
   (population.select_criteria) select the same loans - same loan identifiers (lending_activity.loan_ref), counts and
   original amounts - for every combination of date window, segment and N/A option; the lender's selected loans are
   in the SBA selection of the same criteria (matched by their published fields).
3. Each criterion: FirstDisbursementDate window (presets and custom), Total = Standard + Small (counts and amounts,
   threshold definition benchmark.above unchanged), N/A excluded / included, FY2000 floor on FirstDisbursementDate.
4. Persistence: links, forms, Compare Lenders, audit downloads, saved analyses and the Excel workbook carry the
   criteria; FBX_CONSOLIDATED_CRITERIA=0 restores the earlier criteria; saved analyses stay frozen.
"""
import re
from collections import Counter
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from webapp import analysis as AN
from webapp import app as A
from webapp import benchmark_static_pool as BSP
from webapp import generator_bridge as GB
from webapp import lending_activity as LA
from webapp import population as POP
from webapp import prepayment as PP
from webapp import sba_sources as SS
from webapp import settings

ROOT = Path(__file__).resolve().parents[1]
P9 = "20260930"
needs_release = pytest.mark.skipif(not (ROOT / "source_data" / P9).exists(), reason="release folder absent")
HZ, B = GB.HZ, GB.B
client = TestClient(A.app)
UBB = dict(period=P9, name="United Business Bank", state="CA", cert="57716")
FIN = dict(period=P9, name="FinWise Bank", state="UT", cert="35323")
COMBOS = [("full", None, None, "total", False), ("full", None, None, "above", False), ("full", None, None, "below", True),
          ("10y", None, None, "total", True), ("custom", "2012-03-15", "2018-11-30", "below", False),
          ("fy2000", None, None, "above", True)]


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(settings, "CONSOLIDATED_CRITERIA", True)
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)


def crit(kind="full", start=None, end=None, seg="total", na=False, t=350000):
    return HZ.consolidate(AN.horizon(P9, kind, start, end), t, seg, na)


def table():
    return POP.release_table(GB.periods()[P9], progress=lambda *_: None)


def sig(t, i):
    return (t.fd[i], t.appr[i], t.gross[i], t.industries[t.ind[i]], t.term[i], t.pif[i], t.co[i], t.st[i])


# ---------------------------------------------------------------- 1. the loan-table sources reproduce the release ones
@needs_release
def test_benchmark_groups_reproduce_the_release_benchmark_exactly():
    T = table()
    folder = GB.periods()[P9]
    for kind, t in (("full", 350000), ("10y", 500000)):
        h = AN.horizon(P9, kind)
        idx, _ = POP.select_criteria(T, h, floor=True)
        mine = SS.bench_data(T, idx, t)
        ref = B.aggregate(folder, progress=lambda *_: None, threshold=t, window=HZ.ordinal_window(h))
        assert mine["rows"] == ref["rows"]                         # every grouped row, in the same order
        gaps = lambda d: {k: v for k, v in d["counts"].items() if k.startswith("definition gap")}   # noqa: E731
        if kind == "full":                      # the release benchmark counts its gaps over the whole population
            assert gaps(mine) == gaps(ref)
    # the benchmark population; F-006 (15 December 2026) excludes 637 loans paid or charged off before their first
    # disbursement (independent csv count: 1,414,698 -> 1,414,061)
    assert len(POP.select_criteria(T, AN.horizon(P9), floor=True)[0]) == 1_414_061


@needs_release
def test_prepayment_and_static_pool_grids_reproduce_the_release_grids_exactly():
    T = table()
    folder = GB.periods()[P9]
    idx, _ = POP.select_criteria(T, AN.horizon(P9))
    assert SS.pp_release(T, idx)["industries"] == PP.release_grid(folder, progress=lambda *_: None)["industries"]
    g, ref = SS.bsp_grid(T, idx), BSP.release_grid(folder, progress=lambda *_: None)
    assert g.names == ref.names and all(g.arrays[k] == ref.arrays[k] for k in ref.arrays)


# ---------------------------------------------------------------- 2. one population rule for lender and SBA
@needs_release
@pytest.mark.parametrize("lender", [UBB, FIN])
def test_lender_and_table_filters_select_the_same_loans(lender):
    sel = GB.resolve(P9, lender["name"], lender["state"], lender["cert"])
    ext, _ = AN.bank_data(P9, sel)
    rows = ext["rows"]
    lt = POP.LoanTable.from_rows(rows, GB.period_date(P9))
    assert len(lt) == len(rows)
    T = table()
    sba_all = {}
    for kind, s, e, seg, na in COMBOS:
        h = crit(kind, s, e, seg, na)
        picked = HZ.select_disclosed(rows, h)[0]
        idx, _ = POP.select_criteria(lt, h)
        by_rule = {LA.loan_ref(r) for r in picked}
        by_table = {LA.loan_ref(rows[i]) for i in idx}
        assert by_rule == by_table and len(picked) == len(idx)                       # identifiers and counts
        assert sum(POP.cents(r["GrossApproval"]) for r in picked) == sum(lt.gross[i] for i in idx)   # amounts
        # the lender's selected loans are in the SBA selection of the same criteria (published fields)
        key = (kind, s, e, seg, na)
        if key not in sba_all:
            sidx, _ = POP.select_criteria(T, h)
            sba_all[key] = Counter(sig(T, i) for i in sidx)
        mine = Counter(sig(lt, i) for i in idx)
        assert not (mine - sba_all[key]), "a selected lender loan is missing from the SBA selection"
    ext = rows = lt = None


# ---------------------------------------------------------------- 3. each criterion
@needs_release
def test_window_is_on_first_disbursement_date_for_lender_and_sba():
    T = table()
    h = crit("custom", "2012-03-15", "2018-11-30")
    lo, hi = date(2012, 3, 15).toordinal(), date(2018, 11, 30).toordinal()
    idx, dis = POP.select_criteria(T, h)
    assert idx and all(lo <= T.fd[i] <= hi for i in idx) and dis["no_approval_date"]["loans"] == 0
    approved_outside = sum(1 for i in idx if not (lo <= T.appr[i] <= hi))
    assert approved_outside > 0                                  # disbursement, not approval, decides
    preset = crit("10y")
    assert preset["start"] == "2016-10-01" and "first disbursed" in preset["description"]
    pidx, _ = POP.select_criteria(T, preset)
    assert all(T.fd[i] >= date(2016, 10, 1).toordinal() for i in pidx)


@needs_release
def test_segments_partition_the_population_with_the_unchanged_threshold_rule():
    T = table()
    for t in (350000, 150000):
        n = {}
        for seg in ("total", "above", "below"):
            idx, _ = POP.select_criteria(T, crit(seg=seg, t=t))
            n[seg] = (len(idx), sum(T.gross[i] for i in idx))
            if seg != "total":
                assert all(B.above(T.gross[i] / 100, t) == (seg == "above") for i in idx)
        assert n["total"] == (n["above"][0] + n["below"][0], n["above"][1] + n["below"][1])
    sel = GB.resolve(P9, UBB["name"], UBB["state"], UBB["cert"])
    rows = AN.bank_data(P9, sel)[0]["rows"]
    parts = [HZ.select_disclosed(rows, crit(seg=s))[0] for s in ("total", "above", "below")]
    assert len(parts[0]) == len(parts[1]) + len(parts[2])
    assert all(GB.TA.is_above(r, 350000) for r in parts[1]) and not any(GB.TA.is_above(r, 350000) for r in parts[2])
    rows = parts = None


@needs_release
def test_na_option_and_floor():
    T = table()
    inc, _ = POP.select_criteria(T, crit(na=True))
    exc, dis = POP.select_criteria(T, crit(na=False))
    na_ix = [i for i in inc if POP.is_na(T.industries[T.ind[i]])]
    assert na_ix and len(inc) - len(exc) == len(na_ix) == dis["na"]["loans"]
    assert not any(POP.is_na(T.industries[T.ind[i]]) for i in exc)
    fl, _ = POP.select_criteria(T, crit(na=True), floor=True)
    assert len(fl) == sum(1 for i in inc if T.fd[i] >= HZ.FY2000_START.toordinal())


# ---------------------------------------------------------------- 4. the application with the criteria
@needs_release
def test_dashboard_payload_uses_one_population(on):
    sel = GB.resolve(P9, FIN["name"], FIN["state"], FIN["cert"])
    h = crit("10y", seg="below")
    p = AN.compute(P9, sel, 350000, h)
    rows = HZ.select_disclosed(AN.bank_data(P9, sel)[0]["rows"], h)[0]
    tot = p["bank"]["full"]["total"]["total"]
    assert tot["loans"] == sum(1 for r in rows if r["LoanStatus"].strip() != "COMMIT")
    assert p["bank"]["full"]["below"]["total"]["loans"] == tot["loans"] and p["bank"]["full"]["above"]["total"]["loans"] == 0
    assert p["identity"]["in_horizon"] == len(rows)
    assert not any(r["name"] == GB.GC.NA_SECTOR for r in p["bank"]["full"]["total"]["industry"])
    fy = p["bank"]["fy2000"]["total"]["total"]["loans"]
    assert fy == sum(1 for r in rows if HZ.in_floor(r, h) and r["LoanStatus"].strip() != "COMMIT")
    # SBA: benchmark population = SBA loans meeting the same criteria from 1 October 1999 (the floor)
    t, idx, _ = AN.sba_selection(P9, h, floor=True)
    assert B.totals(AN.bench_data(P9, 350000, h)) == (len(idx), sum(round(t.gross[i] / 100) for i in idx))
    assert p["prepayment"]["benchmark"] and not p["prepayment"].get("benchmark_note")      # horizon applied to SBA
    assert not (p[AN.BA.PAYLOAD_KEY].get("horizon_note"))
    rows = None


@needs_release
def test_criteria_travel_with_every_link_form_and_download(on):
    q = dict(FIN, threshold="350,000", horizon="custom", hstart="2012-03-15", hend="2018-11-30", seg="above", na="1")
    t = client.get("/dashboard", params=q).text
    assert 'id="cbar"' in t and "seg=above" in t and "na=1" in t
    assert t.count('name="seg" value="above"') >= 3                 # threshold, horizon, job and save forms
    assert "N/A and missing NAICS:</span>" not in t                  # the exact card follows the page criterion
    for path in ("/dashboard/exact-loan-age/section", "/dashboard/exact-loan-age/industries",
                 "/dashboard/exact-loan-age.csv"):
        assert client.get(path, params=q).status_code == 200
    assert client.get("/dashboard/prepayment/industries", params=dict(q, year=2017)).status_code == 200
    assert client.get("/dashboard/audit.xlsx", params=dict(q, section="eligibility")).status_code == 200
    assert client.get("/dashboard", params=dict(q, seg="medium")).status_code == 200      # refused, shown on the page
    c = client.get("/compare", params={"period": P9, "l": "UT|35323|FinWise Bank", "seg": "below", "na": "0"}).text
    assert 'id="crit-row"' in c and "seg=below" in c
    sec = client.get("/dashboard/exact-loan-age/section", params=q).json()
    assert "first disbursed 2012-03-15 to 2018-11-30" in sec["population"]["sba"] and "Standard loans only" in sec["population"]["sba"]


def test_switch_off_restores_the_earlier_criteria(monkeypatch):
    monkeypatch.setattr(settings, "CONSOLIDATED_CRITERIA", False)
    h = A.resolve_pinned(P9, "10y", "", "", "", "350,000", "above", "1")
    assert not HZ.is_consolidated(h) and HZ.key(h) == ("10y", h["start"], h["end"])


def test_saved_analysis_keeps_its_criteria_and_old_ones_stay_frozen():
    old = {"kind": "full", "label": "Full available history", "filter": False, "start": None, "end": "2026-09-30",
           "as_of": "2026-09-30"}
    assert not HZ.is_consolidated(old) and HZ.key(old) == ("full",)
    new = HZ.consolidate(dict(old), 350000, "below", True)
    assert HZ.key(new) == ("full", "fd", "below", 350000, True)
    from webapp import compare as CMP
    assert any(k[0].startswith("Analysis criteria") for k in CMP._FIELDS)      # saved analyses compared on criteria
    f = next(k for k in CMP._FIELDS if k[0].startswith("Analysis criteria"))
    assert f[1]({"horizon": old}) == ("approval",)                          # earlier analyses stay comparable
    assert f[1]({"horizon": new}) == ("disbursement", "below", True)
    assert f[1]({"horizon": new}) != f[1]({"horizon": HZ.consolidate(dict(old), 350000, "below", False)})


@needs_release
def test_workbook_carries_the_criteria(on):
    form = {"token": A.FORM_TOKEN, "period": P9, "name": FIN["name"], "state": FIN["state"], "cert": FIN["cert"],
            "threshold": "350,000", "horizon": "10y", "seg": "below", "na": "0"}
    r = client.post("/jobs", data=form, follow_redirects=False)
    assert r.status_code == 303
    assert A.jobs.wait_idle(900), "timeout: the workbook job did not finish"
    job = A.jobs.load(r.headers["location"].rsplit("/", 1)[1])
    assert job["status"] == "succeeded", job.get("error")
    assert all(ok for _, ok, _ in job["result"]["checks"])
    assert job["result"]["file"].endswith("_HZ10y_Small.xlsx")
    gi = dict(job["result"]["generation_info"])
    assert "Small" in gi["Analysis criteria: loan segment"] and gi["Analysis criteria: N/A and missing NAICS"].startswith("excluded")
    sel = GB.resolve(P9, FIN["name"], FIN["state"], FIN["cert"])
    h = A.resolve_pinned(P9, "10y", "", "", "", "350,000", "below", "0")
    n = len(HZ.select_disclosed(AN.bank_data(P9, sel)[0]["rows"], h)[0])
    import openpyxl
    wb = openpyxl.load_workbook(Path(A.jobs.job_dir(job["id"])) / job["result"]["file"], read_only=True)
    assert wb["FOIA"].max_row - 1 == n                                 # the workbook's loans = the dashboard's


@needs_release
def test_exact_section_applies_one_na_option_to_lender_and_sba(on):
    """Clarification 2026-12-14: N/A Included / Excluded is a shared criterion, never permanent; the exact loan-age
    section applies the selected option to the lender as well as the SBA benchmark (it had applied it to SBA only)."""
    sel = GB.resolve(P9, UBB["name"], UBB["state"], UBB["cert"])
    rows = AN.bank_data(P9, sel)[0]["rows"]
    n_na = sum(1 for r in rows if HZ.is_na_industry(r.get("NaicsDescription")))
    assert n_na > 0
    out = {}
    for na in (False, True):
        h = crit(na=na)
        sec = AN.exact_section(P9, sel, 350000, h)
        assert "error" not in sec, sec.get("error")
        assert sec["options"]["include_na"] is na
        out[na] = sec
        q = dict(UBB, threshold="350,000", na="1" if na else "0")
        assert client.get("/dashboard/exact-loan-age/section", params=q).json()["options"]["include_na"] is na
    lender = lambda s: s["lender"]["total"]["loans"] if "total" in s["lender"] else None   # noqa: E731
    if lender(out[True]) is not None:
        assert lender(out[True]) - lender(out[False]) == n_na
    assert "N/A and missing NAICS excluded" in out[False]["population"]["lender"]
    assert "N/A and missing NAICS included" in out[True]["population"]["lender"]
    rows = None


# ---------------------------------------------------------------- consistency corrections accepted 2026-12-14
@needs_release
def test_downloads_and_drilldown_use_the_criteria_population_in_full_history(on):
    """Full history with a segment / N/A option: the audit download's Loans sheet, the drill-down and the
    prepayment audit's SBA grid follow the criteria (they had filtered only for a date window)."""
    import openpyxl
    sel = GB.resolve(P9, FIN["name"], FIN["state"], FIN["cert"])
    h = crit(seg="below")
    rows = HZ.select_disclosed(AN.bank_data(P9, sel)[0]["rows"], h)[0]
    q = dict(FIN, threshold="350,000", seg="below", na="0")
    r = client.get("/dashboard/audit.xlsx", params=dict(q, section="prepayment"))
    assert r.status_code == 200
    import io
    wb = openpyxl.load_workbook(io.BytesIO(r.content), read_only=True)
    it = wb["Loans"].iter_rows(values_only=True)
    head = next(it)
    col = next(i for i, x in enumerate(head) if str(x).startswith("In analysis population"))
    assert sum(1 for x in it if x and x[col] == "Y") == len(rows)    # every eligible loan listed; Y = the selection
    grid = AN.sba_source(P9, h, "pp", sorted({x[GB.GC.F_SECTOR] for x in rows}))
    ws = wb["Benchmark_grid"]
    got = {(a[0], a[1]): a[2] for a in ws.iter_rows(min_row=2, values_only=True) if a and a[0]}
    name, g = next((n, g) for n, g in grid["industries"].items() if g["orig"])
    y = max(g["orig"])
    assert got[(name, y)] == pytest.approx(g["orig"][y])             # the criteria grid, not the whole release
    years = sorted({int(x["FirstDisbursementDate"][-4:]) if "/" in x["FirstDisbursementDate"]
                    else int(x["FirstDisbursementDate"][:4]) for x in rows})
    d = client.get("/dashboard/loans", params=dict(q, dim="year", value=str(years[-1]))).json()
    assert d["totals"]["loans"] <= len(rows) and all(GB.TA.is_above(x, 350000) is False for x in rows[:50])
    assert d["totals"]["loans"] == sum(1 for x in rows if (int(x["FirstDisbursementDate"][-4:]) if "/" in
                                       x["FirstDisbursementDate"] else int(x["FirstDisbursementDate"][:4])) == years[-1])
    wb = rows = None


def test_cre_uses_the_approved_120_months_under_the_criteria(monkeypatch, on):
    monkeypatch.setattr(settings, "CRE_TERM_MONTHS", 180)
    monkeypatch.setattr(AN.M, "approved", lambda: True)
    assert AN.cre_months() == settings.CRE_TERM_APPROVED == 120
    monkeypatch.setattr(settings, "CONSOLIDATED_CRITERIA", False)
    assert AN.cre_months() == 180                                     # earlier criteria: the exploratory override


@needs_release
def test_wording_names_the_disbursement_basis(on):
    q = dict(FIN, threshold="350,000", horizon="10y", seg="total", na="0")
    t = client.get("/dashboard", params=q).text
    assert "loans first disbursed 2016-10-01 to 2026-09-30" in t
    assert "Selected loans and performance years" in t                # horizon vs calendar performance years
    assert "every approval year" not in t and "Approval dates select" not in t and "<th>Approval years</th>" not in t
    from webapp import compare as CMP
    h = crit("10y")
    assert "first disbursed" in CMP.scope(h)["full_long"] and "approved" in CMP.scope(AN.horizon(P9, "10y"))["full_long"]
    from bank_workbook_generator import horizon_report as HR
    rows = dict(HR.info_rows(h, {"excluded": {"lender": {"loans": 0, "orig": 0}, "benchmark": {"loans": 0, "orig": 0}},
                                 "benchmark": {"industries_in_horizon": 3, "industries_all_history": 4}}, 10, 5))
    assert "Analysis horizon: disbursement window" in rows and "Analysis horizon: approval window" not in rows
    assert "first disbursed" in rows["Analysis horizon: SBA benchmark"]
    from webapp import traceability as TR
    texts = " ".join(str(v) for e in TR.for_section("headline", True) for v in e.values())
    assert "ApprovalFiscalYear" not in texts and "first disbursed" in texts
