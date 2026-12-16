"""SBA benchmark Annual Implied CPR by industry (client request 16 December 2026; owner decisions 1-8 of the same day):
prepayment.sba_population, analysis.sba_industry, implied_cpr.sba_view and the dashboard / saved-analysis routes.

The section reuses the page's own SBA source (the per-industry grids the prepayment benchmark already sums), the
prepayment roll-forward (prepayment.rates) and the Average Implied CPR / N rules (implied_cpr.annual / average, C-11 and
C-13). All Industries = the combined loans of the lender's industries = the page's SBA benchmark. Independent figures:
the FOIA audit session's oracle (21 selections, 267 N values) matched exactly; the definition point on loans first
disbursed after the AsOfDate (counted in the population, in no year: rule F4) is asserted here.
"""
import json
import math
import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from webapp import analysis as AN
from webapp import app as A
from webapp import implied_cpr as I
from webapp import prepayment as PP
from webapp import saved as SV
from webapp import settings

ROOT = Path(__file__).resolve().parents[1]
P = "20260930"
HAVE = (ROOT / "source_data" / P).exists()
UBB = {"name": "United Business Bank", "state": "CA", "cert": "57716"}
client = TestClient(A.app)


def geo(rates):
    return 1 - math.prod(1 - r for r in rates) ** (1 / len(rates))


def release(as_of, industries):
    """A synthetic release: {industry: [(first disbursement, gross, pif date or None, co date or None)]}."""
    d = date.fromisoformat(as_of)
    grids = {}
    for name, loans in industries.items():
        g = grids[name] = PP.new_grid()
        for fd, gross, pif, co in loans:
            PP._add(g, d, date.fromisoformat(fd), gross, date.fromisoformat(pif) if pif else None,
                    date.fromisoformat(co) if co else None, gross * 0.5 if co else 0.0, "P I F" if pif else "EXEMPT")
    return {"as_of": as_of, "as_of_date": d, "industries": grids}, d


def book(first, last, n=20, step=1):
    """n loans a year of $100 from `first` to `last`, every loan paid off three years later (if observed)."""
    out = []
    for y in range(first, last + 1):
        for i in range(n):
            out.append((f"{y}-03-01", 100.0, f"{y + 3}-06-30" if i % step == 0 else None, None))
    return out


# ---------------------------------------------------------------- population (prepayment.sba_population)
def test_all_industries_is_the_combined_population_not_an_average():
    rel, d = release("2026-09-30", {"A": book(2000, 2026), "B": book(2010, 2026, n=5, step=2)})
    a = PP.sba_population(rel, ["A", "B"], None, d)
    one = {k: PP.sba_population(rel, ["A", "B"], k, d) for k in ("A", "B")}
    assert a["loans"] == one["A"]["loans"] + one["B"]["loans"]
    ra = {r["year"]: r for r in a["rows"]}
    for y in (2015, 2020, 2025):
        rows = [{r["year"]: r for r in one[k]["rows"]}[y] for k in ("A", "B")]
        assert ra[y]["pif"] == sum(r["pif"] for r in rows) and ra[y]["opening"] == sum(r["opening"] for r in rows)
        assert ra[y]["pif_rate"] == pytest.approx(sum(r["pif"] for r in rows) / sum(r["opening"] for r in rows))
    # identical to the page's benchmark (prepayment.panel's add() of the same grids)
    assert a["rows"] == [{k: r[k] for k in PP.ROW_KEYS} for r in PP.rates(PP.add(rel["industries"], ["A", "B"]), d)["rows"]]


def test_own_years_and_no_loans_message():
    rel, d = release("2026-09-30", {"A": book(2000, 2026), "B": book(2019, 2026), "C": []})
    assert PP.sba_population(rel, ["A", "B", "C"], "B", d)["rows"][0]["year"] == 2019       # the population's own years
    none = PP.sba_population(rel, ["A", "B", "C"], "C", d)
    assert none["available"] is False and "No eligible SBA 7(a) loans" in none["reason"]
    assert PP.sba_population(rel, ["A", "B", "D"], "D", d)["available"] is False             # absent from the source
    with pytest.raises(ValueError):
        PP.sba_population(rel, ["A", "B"], "Z", d)                                              # not a lender industry


def test_date_exceptions_counted_in_the_population_in_no_year():
    rel, d = release("2026-09-30", {"A": book(2020, 2026) + [("2026-10-01", 300.0, None, None)]})
    sec = PP.sba_population(rel, ["A"], "A", d)
    assert sec["loans"] == 7 * 20 + 1 and sec["date_exceptions"] == {"loans": 1, "orig": 300.0}
    assert sec["orig"] == 7 * 20 * 100.0 + 300.0 and max(r["year"] for r in sec["rows"]) == 2026


# ---------------------------------------------------------------- view (implied_cpr.sba_view)
def test_view_uses_the_same_average_and_its_own_n():
    rel, d = release("2026-09-30", {"A": book(2000, 2026, step=2)})
    v = I.sba_view(PP.sba_population(rel, ["A"], "A", d), {"kind": "full", "filter": False}, "4", "A")
    a = v["annual"]
    assert a["n_input"]["selected"] == 4 and a["n_input"]["max"] == 20                        # 2006-2025
    use = [y for y in a["years"] if y["in_average"]][-4:]
    assert a["average"]["bank"] == pytest.approx(geo([y["bank"] for y in use]), rel=1e-12)
    assert "the selected SBA population" in a["average"]["text"] and "the bank" not in a["average"]["text"]
    assert all("the bank" not in t for y in a["years"] for t in y["sentences"])
    assert v["industry_label"] == "A" and v["loans"] == 27 * 20
    assert I.sba_view(PP.sba_population(rel, ["A"], None, d))["industry_label"] == "All Industries"


@pytest.mark.parametrize("as_of, full_max", [("2026-09-30", 20), ("2031-06-30", 25), ("2040-12-31", 35)])
def test_future_releases_raise_the_sba_maximum(as_of, full_max):
    y = int(as_of[:4])
    rel, d = release(as_of, {"A": book(1995, y)})
    a = I.sba_view(PP.sba_population(rel, ["A"], "A", d), {"kind": "full", "filter": False})["annual"]
    assert a["n_input"]["max"] == full_max


def test_small_industry_maximum_follows_its_own_first_year():
    rel, d = release("2026-09-30", {"A": book(2000, 2026), "S": book(2019, 2026, n=1)})
    a = I.sba_view(PP.sba_population(rel, ["A", "S"], "S", d), {"kind": "10y", "filter": True})["annual"]
    assert a["n_input"]["max"] == 7 and a["average"]["window"] == [2019, 2025]


def test_unavailable_benchmark_and_bank_card_unchanged():
    v = I.sba_view(None, {"kind": "10y", "filter": True}, None, "A")
    assert "Full history only" in v["unavailable"]
    # the lender vs SBA card keeps its wording (subject defaults to the bank)
    rel, d = release("2026-09-30", {"A": book(2000, 2026)})
    sec = PP.sba_population(rel, ["A"], "A", d)
    pp = {"available": True, "as_of": sec["as_of"], "lender": {"rows": sec["rows"]}, "benchmark": None}
    assert "a year for the bank" in I.annual(pp, {"kind": "10y"})["average"]["text"]


# ---------------------------------------------------------------- real release: routes, saved analyses
def page_payload(html):
    return json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', html, re.S).group(1)
                      .replace("<\\/", "</"))


@pytest.fixture
def released(monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)
    monkeypatch.setattr(settings, "ENABLE_PENDING_METHODOLOGY", False)
    monkeypatch.setattr(settings, "CONSOLIDATED_CRITERIA", True)
    AN._result_cache.clear(); AN._cre_cache.clear(); AN._bsp_cache.clear()      # noqa: E702
    yield
    AN._result_cache.clear(); AN._cre_cache.clear(); AN._bsp_cache.clear()      # noqa: E702


Q10 = {"period": P, **UBB, "threshold": "350,000", "horizon": "10y"}


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_all_industries_equals_the_page_benchmark_for_every_n(released):
    page = page_payload(client.get("/dashboard", params=Q10).text)
    assert 'Loan Origination</span>' in client.get("/dashboard", params=Q10).text
    res = client.get("/dashboard/prepayment/sba-industry", params={**Q10, "industry": ""}).json()
    a, b = res["view"]["annual"], page["annual_cpr"]
    assert res["view"]["loans"] == page["prepayment"]["benchmark"]["loans"] == 322374
    assert len(res["industries"]) == page["prepayment"]["benchmark"]["industries"] == 148
    for k, av in a["averages"].items():                                    # same window -> the page's SBA average
        pv = b["averages"].get(k)
        if pv and pv["window"] == av["window"]:
            assert av["bank"] == pv["sba"] and av["missing_years"] == pv["missing_years"]
    assert a["averages"]["10"]["bank_text"] == "9.21%" and a["averages"]["10"]["missing_years"] == [2016]


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_industry_options_follow_the_criteria(released):
    def opts(**q):
        return client.get("/dashboard/prepayment/sba-industry", params={**Q10, "horizon": "full", **q}).json()["industries"]
    assert "N/A" not in opts(na="0") and "N/A" in opts(na="1")
    below = client.get("/dashboard/prepayment/sba-industry", params={**Q10, "seg": "below", "threshold": "500,000"}).json()
    assert len(below["industries"]) == 77 and below["view"]["loans"] == 171745
    assert client.get("/dashboard/prepayment/sba-industry", params={**Q10, "industry": "Not an industry"}).status_code == 400
    one = client.get("/dashboard/prepayment/sba-industry", params={**Q10, "industry": "Full-Service Restaurants"}).json()
    assert one["view"]["loans"] == 24340 and one["view"]["annual"]["averages"]["10"]["bank_text"] == "7.69%"


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_saved_analysis_keeps_industry_and_n(released, monkeypatch):
    monkeypatch.setattr(A, "submit_job", lambda *a, **k: {"id": "b" * 32})
    hz = page_payload(client.get("/dashboard", params=Q10).text)["criteria"]["horizon"]
    form = {"token": A.FORM_TOKEN, **Q10, "threshold": "350000", "hpin": f"{hz['start']}..{hz['end']}",
            "sba_ind": "Full-Service Restaurants", "sba_n": "5"}
    r = client.post("/analyses", data=form, follow_redirects=False)
    aid = r.headers["location"].rsplit("/", 1)[1]
    rec = SV.load(aid)
    assert (rec["sba_industry"], rec["sba_n"]) == ("Full-Service Restaurants", 5) and SV.integrity(rec, None) == []
    assert not {"sba_industry", "sba_n"} & set(rec["payload"])                   # beside the frozen figures
    v = client.get(f"/analyses/{aid}/prepayment/sba-industry").json()["view"]
    live = client.get("/dashboard/prepayment/sba-industry", params={**Q10, "industry": "Full-Service Restaurants",
                                                                     "sba_n": "5"}).json()["view"]
    assert v["annual"]["n_input"]["selected"] == 5 and v["annual"]["average"] == live["annual"]["average"]
    assert v["rows"] == live["rows"] and SV.load(aid) == rec
    bad = client.post("/analyses", data=dict(form, sba_n="99"), follow_redirects=False)
    assert bad.status_code == 400 and "Not saved (SBA industry section)" in bad.text


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_saved_section_refused_when_the_source_cannot_be_verified(released, monkeypatch):
    monkeypatch.setattr(A, "submit_job", lambda *a, **k: {"id": "c" * 32})
    r = client.post("/analyses", data={"token": A.FORM_TOKEN, "period": P, **UBB, "threshold": "350000"},
                    follow_redirects=False)
    aid = r.headers["location"].rsplit("/", 1)[1]
    monkeypatch.setattr(A, "saved_source_problems", lambda *a, **k: (["the source files differ"], ""))
    res = client.get(f"/analyses/{aid}/prepayment/sba-industry")
    assert res.status_code == 409 and "cannot be verified" in res.json()["detail"]


def test_kill_switch_has_no_section(monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", False)
    assert client.get("/dashboard/prepayment/sba-industry", params={**Q10, "industry": ""}).status_code == 404


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_earlier_criteria_follow_the_pages_r5_benchmark(monkeypatch):
    """Approved methodology on, consolidated criteria off (the rollback configuration): the live page's SBA benchmark
    leaves out the N/A industry (approved R-5) and is shown for Full history only (U-7); the section follows it."""
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)
    monkeypatch.setattr(settings, "ENABLE_PENDING_METHODOLOGY", False)
    monkeypatch.setattr(settings, "CONSOLIDATED_CRITERIA", False)
    AN._result_cache.clear(); AN._cre_cache.clear(); AN._bsp_cache.clear()      # noqa: E702
    q = {"period": P, **UBB, "threshold": "350,000"}
    page = page_payload(client.get("/dashboard", params=q).text)
    res = client.get("/dashboard/prepayment/sba-industry", params={**q, "industry": ""}).json()
    assert "N/A" not in res["industries"] and len(res["industries"]) == 379
    assert res["view"]["loans"] == page["prepayment"]["benchmark"]["loans"] == 1311809
    a, b = res["view"]["annual"], page["annual_cpr"]
    assert a["average"]["bank"] == b["average"]["sba"] and a["average"]["window"] == b["average"]["window"]
    assert all(av["bank"] == b["averages"][k]["sba"] for k, av in a["averages"].items()
               if k in b["averages"] and b["averages"][k]["window"] == av["window"])
    off = client.get("/dashboard/prepayment/sba-industry", params={**q, "horizon": "10y", "industry": ""}).json()
    assert "Full history only" in off["view"]["unavailable"]
    AN._result_cache.clear(); AN._cre_cache.clear(); AN._bsp_cache.clear()      # noqa: E702


# ---------------------------------------------------------------- Release 2.1: industries and AsOfDate from the cached result
def _route(**q):
    return client.get("/dashboard/prepayment/sba-industry", params={**Q10, **q})


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_cached_result_replaces_the_lender_reload_with_identical_output(released, monkeypatch):
    AN._result_cache.clear()
    fallback = {k: _route(industry=k).json() for k in ("", "Full-Service Restaurants")}      # no cached result yet
    assert client.get("/dashboard", params=Q10).status_code == 200                        # the page caches its result
    def no_reload(*a, **k):
        raise AssertionError("the lender's records were reloaded")
    monkeypatch.setattr(AN, "bank_data", no_reload)
    for k, want in fallback.items():
        assert _route(industry=k).json() == want                                          # identical, no reload


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_without_a_cached_result_the_original_path_is_taken(released, monkeypatch):
    AN._result_cache.clear()
    calls = []
    real = AN.bank_data
    monkeypatch.setattr(AN, "bank_data", lambda *a, **k: calls.append(1) or real(*a, **k))
    assert _route(industry="").status_code == 200 and calls
    assert AN.cached_scope(P, A.GB.resolve(P, *UBB.values()), 350000, A.resolve_pinned(P, "10y", "", "", "", "350,000", "", "")) is None


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_another_populations_result_is_never_used(released):
    """Different criteria are different keys; an entry whose identity does not match the request is refused."""
    AN._result_cache.clear()
    assert client.get("/dashboard", params={**Q10, "seg": "below"}).status_code == 200    # only the Small population cached
    sel = A.GB.resolve(P, *UBB.values())
    total = A.resolve_pinned(P, "10y", "", "", "", "350,000", "total", "0")
    small = A.resolve_pinned(P, "10y", "", "", "", "350,000", "below", "0")
    assert AN.cached_scope(P, sel, 350000, total) is None and AN.cached_scope(P, sel, 350000, small) is not None
    assert AN.cached_scope(P, sel, 500000, small) is None                                  # other threshold
    other = A.GB.resolve(P, "Northeast Bank", "ME", "19690")
    assert AN.cached_scope(P, other, 350000, small) is None                                 # other lender
    # a corrupted entry (identity not the request's) under the request's key: refused, original path taken
    key = (P, sel["bank_name"], sel["bank_state"], sel["cert"], tuple(sel["location_ids"]), 350000) + AN.HZ.key(small)
    entry = AN._result_cache[key]
    AN._result_cache[key] = dict(entry, criteria=dict(entry["criteria"], bank_name="Someone Else"))
    try:
        assert AN.cached_scope(P, sel, 350000, small) is None
    finally:
        AN._result_cache[key] = entry


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_two_lenders_cached_each_gets_its_own_industries(released):
    AN._result_cache.clear()
    neb = {**Q10, "name": "Northeast Bank", "state": "ME", "cert": "19690"}
    want = {}
    for q in (Q10, neb):                                          # reference: the original path (nothing cached)
        want[q["name"]] = client.get("/dashboard/prepayment/sba-industry", params={**q, "industry": ""}).json()
    for q in (Q10, neb):
        client.get("/dashboard", params=q)
    for q in (neb, Q10, neb):                                     # interleaved: each request reads only its own key
        assert client.get("/dashboard/prepayment/sba-industry", params={**q, "industry": ""}).json() == want[q["name"]]


def test_busy_lock_falls_back_quickly(monkeypatch):
    import threading
    import time
    monkeypatch.setattr(AN, "RESULT_PEEK_WAIT_S", 0.2)
    held, release = threading.Event(), threading.Event()
    def hold():
        with AN._lock:
            held.set(); release.wait(5)
    t = threading.Thread(target=hold); t.start(); held.wait(5)
    try:
        t0 = time.monotonic()
        assert AN.cached_scope(P, {"bank_name": "X", "bank_state": "CA", "cert": "1", "location_ids": []}, 350000,
                               {"kind": "full", "filter": False}) is None
        assert time.monotonic() - t0 < 1.0
    finally:
        release.set(); t.join()


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_saved_analysis_verification_unchanged(released, monkeypatch):
    monkeypatch.setattr(A, "submit_job", lambda *a, **k: {"id": "d" * 32})
    r = client.post("/analyses", data={"token": A.FORM_TOKEN, "period": P, **UBB, "threshold": "350000"}, follow_redirects=False)
    aid = r.headers["location"].rsplit("/", 1)[1]
    client.get("/dashboard", params={"period": P, **UBB, "threshold": "350,000"})          # a cached live result exists
    seen = []
    real = A.saved_source_problems
    monkeypatch.setattr(A, "saved_source_problems", lambda *a, **k: seen.append(1) or real(*a, **k))
    assert client.get(f"/analyses/{aid}/prepayment/sba-industry").status_code == 200 and seen   # still verified


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_f4_only_industry_is_listed_on_both_paths(released):
    """An industry whose only lender loan is first disbursed after the AsOfDate (rule F4: in the population, in no
    year): Grasshopper Bank (NY 59113), Wholesale Trade Agents and Brokers, FD 2026-10-01 (September release). The
    cached result's industry table counts it, so the cached path lists it exactly as the original path does."""
    q = {"period": P, "name": "Grasshopper Bank National Association", "state": "NY", "cert": "59113", "threshold": "350,000"}
    sel = A.GB.resolve(P, q["name"], q["state"], q["cert"])
    for na in ("0", "1"):
        AN._result_cache.clear()
        fallback = client.get("/dashboard/prepayment/sba-industry", params={**q, "na": na, "industry": ""}).json()
        client.get("/dashboard", params={**q, "na": na})
        h = A.resolve_pinned(P, "full", "", "", "", "350,000", "", na)
        assert AN.cached_scope(P, sel, 350000, h) is not None                               # the cached path is taken
        cached = client.get("/dashboard/prepayment/sba-industry", params={**q, "na": na, "industry": ""}).json()
        assert cached == fallback and "Wholesale Trade Agents and Brokers" in cached["industries"]
        assert len(cached["industries"]) == 176 and cached["view"]["loans"] == 983063
