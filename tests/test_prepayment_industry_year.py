"""Prepayments, By industry: the selected year on request (client request 2026-12-07).

The table for any year is the same per-industry roll-forward (prepayment.rates) the dashboard already uses for the
last complete year; the stored payload is unchanged. Endpoints for live dashboards and saved analyses (the saved
year is returned frozen; other years only from the verified source release)."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from webapp import analysis as AN
from webapp import app as A
from webapp import generator_bridge as GB
from webapp import prepayment as PP
from webapp import saved as SV
from webapp import settings

from tests.test_prepayment import AS_OF, LOANS

ROOT = Path(__file__).resolve().parents[1]
P = "20260930"
HAVE = (ROOT / "source_data" / P).exists()
UBB = ("United Business Bank", "CA", "57716")
client = TestClient(A.app)


def test_hand_loans_any_year_equals_the_rates_rows():
    lg = PP.grid(LOANS, AS_OF, key=PP.by_industry)
    for y in range(2020, 2027):
        res = PP.industry_year(LOANS, AS_OF, y)
        want = {k: {r["year"]: r for r in PP.rates(lg[k], AS_OF)["rows"]}.get(y) for k in lg}
        got = {r["name"]: r for r in res["industries"]}
        assert set(got) == {k for k, r in want.items() if r and r["opening"]}
        for k, r in got.items():
            for f in ("opening", "pif", "pif_n", "co", "co_n", "pif_rate", "liq_rate", "severity"):
                assert r[f] == want[k][f]
        assert res["partial"] == (y == 2026) and res["months"] == (9 if y == 2026 else 12)
        assert res["benchmark"] is False and all(r["bench_pif_rate"] is None for r in res["industries"])


def test_years_outside_the_lenders_range_are_refused():
    with pytest.raises(ValueError):
        PP.industry_year(LOANS, AS_OF, 2019)
    with pytest.raises(ValueError):
        PP.industry_year(LOANS, AS_OF, 2027)


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_default_year_equals_the_stored_panel_and_other_years_use_the_same_benchmark():
    folder = GB.GC.PROJECT_ROOT / "source_data" / P
    rows = GB.S.extract_bank(UBB[0], UBB[1], folder, cert=UBB[2])["rows"]
    rel = PP.release_grid(folder, progress=lambda *_: None)
    as_of = rel["as_of_date"]
    p = PP.panel(rows, as_of, rel)
    assert PP.industry_year(rows, as_of, p["last_complete_year"], rel)["industries"] == p["industries"]
    res = PP.industry_year(rows, as_of, 2015, rel)
    assert res["benchmark"] and res["industries"] and not res["pif_dates_caveat"]
    for r in res["industries"]:
        b = {x["year"]: x for x in PP.rates(rel["industries"][r["name"]], as_of)["rows"]}[2015]
        assert (r["bench_opening"], r["bench_pif_rate"], r["bench_liq_rate"]) == (b["opening"], b["pif_rate"], b["liq_rate"])
    assert PP.industry_year(rows, as_of, 2004, rel)["pif_dates_caveat"]


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_dashboard_endpoint():
    q = {"period": P, "name": UBB[0], "state": UBB[1], "cert": UBB[2]}
    payload = AN.compute(P, GB.resolve(P, *UBB), 350000)
    r = client.get("/dashboard/prepayment/industries", params=dict(q, year=payload["prepayment"]["last_complete_year"]))
    assert r.status_code == 200
    assert json.loads(json.dumps(payload["prepayment"]["industries"])) == r.json()["industries"]
    assert client.get("/dashboard/prepayment/industries", params=dict(q, year=1980)).status_code == 400
    r = client.get("/dashboard/prepayment/industries", params=dict(q, year=2010))
    assert r.status_code == 200 and r.json()["year"] == 2010 and r.json()["benchmark"]
    # under an analysis horizon the benchmark is not shown, as in the stored section
    r = client.get("/dashboard/prepayment/industries", params=dict(q, year=2025, horizon="5y"))
    assert r.status_code == 200 and r.json()["benchmark"] is False


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_saved_analysis_endpoint():
    sel = GB.resolve(P, *UBB)
    a = SV.save(settings.LOCAL_USER, AN.compute(P, sel, 350000, provisional=False), "0" * 32, "both", None)
    last = a["payload"]["prepayment"]["last_complete_year"]
    r = client.get(f"/analyses/{a['id']}/prepayment/industries", params={"year": last})
    assert r.status_code == 200 and r.json()["source"] == "Saved figures"
    assert r.json()["industries"] == json.loads(json.dumps(a["payload"]["prepayment"]["industries"]))
    r = client.get(f"/analyses/{a['id']}/prepayment/industries", params={"year": 2012})
    assert r.status_code == 200 and "not part of the saved figures" in r.json()["source"]
    live = client.get("/dashboard/prepayment/industries",
                      params={"period": P, "name": UBB[0], "state": UBB[1], "cert": UBB[2], "year": 2012}).json()
    # a saved analysis keeps its saved industries (N/A included, as its saved year); a live dashboard, with the approved
    # methodology, leaves out N/A and missing NAICS in every year (decision 1, 8 December 2026)
    if settings.APPROVED_METHODOLOGY:
        from webapp import naics_exclusion as NX
        assert [x for x in r.json()["industries"] if not NX.excluded_name(x["name"], NX.APPROVED_SETTINGS)] == live["industries"]
        assert "N/A" in {x["name"] for x in r.json()["industries"]} and "naics_exclusion" not in r.json()
    else:
        assert r.json()["industries"] == live["industries"]
    # the saved record itself is not changed by the request
    assert SV.load(a["id"])["payload"]["prepayment"] == a["payload"]["prepayment"]


def test_page_has_the_selector_and_basis_lines():
    html = (ROOT / "webapp" / "templates" / "dashboard.html").read_text()
    for s in ('id="pp-ind-sel"', 'id="pp-ind-basis"', "/prepayment/industries?", "Selected year:",
              "SBA benchmark population:", "Comparison basis:"):
        assert s in html
