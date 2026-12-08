"""R-17 Implied CPR by loan age (webapp/implied_cpr.py), revised specification of 8 Dec 2026.

CPR(k) = 1 - (1 - s(k))^(1/k), k = calendar year - vintage year, s = the static-pool cumulative paid-in-full share
(per vintage) or the displayed pooled loan-age curve point. Hand-computed formula and every explicit case; pre-2005
indicators; the payload, saved record and Prepayments cumulative table are unchanged; independent recompute for
United Business Bank (CA, cert 57716, release 20260930) from the triangle cells, bank and SBA; dashboard, saved
analysis and Compare Lenders pages. Tests needing the loan-age / SBA sections switch the pending-methodology flag on
for their duration (as tests/test_benchmark_analysis.py)."""
import json
import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from webapp import analysis as AN
from webapp import app as A
from webapp import generator_bridge as GB
from webapp import implied_cpr as I
from webapp import loan_age as LA
from webapp import saved as SV
from webapp import settings

ROOT = Path(__file__).resolve().parents[1]
P = "20260930"
HAVE = (ROOT / "source_data" / P).exists()
UBB = {"name": "United Business Bank", "state": "CA", "cert": "57716"}
client = TestClient(A.app)


def sp_of(years, last, vint, pf=2005):
    """A static-pool dict (static_pool.result's shape) from {vintage: (orig_mm, {calendar year: pif_mm})}."""
    out = []
    for v, (orig, pif) in sorted(vint.items()):
        pm = [pif.get(y, 0.0) for y in years]
        run, curve = 0.0, []
        for y, x in zip(years, pm):
            run += x / orig if orig else 0.0
            if v <= y <= last:
                curve.append(run)
        out.append({"year": v, "orig_mm": orig, "loans": 20, "pif_mm": pm, "co_mm": [0.0] * len(years),
                    "curve_pif": curve, "curve_co": [0.0] * len(curve)})
    return {"years": years, "last_observed_year": last, "vintages": out, "pif_dates_from": pf}


# ---------------------------------------------------------------- 1. formula and explicit cases
def test_formula_and_every_case():
    assert I.cpr(0.19, 2) == (pytest.approx(0.1, abs=1e-15), None)          # 1 - 0.81^(1/2)
    assert I.cpr(0.271, 3)[0] == pytest.approx(0.1, abs=1e-12)              # 1 - 0.729^(1/3)
    assert I.cpr(0.5, 2)[0] == pytest.approx(1 - 0.5 ** 0.5, abs=1e-15)
    assert I.cpr(0.25, 1) == (0.25, None)                                    # k = 1: the share itself
    assert I.cpr(1.0, 7) == (1.0, None)                                      # s = 1: 100%
    assert I.cpr(0.0, 7) == (0.0, None)
    assert I.cpr(0.3, 0) == (None, "no_seasoning")
    assert I.cpr(0.3, 4, partial=True) == (None, "partial_year")
    assert I.cpr(0.3, 4, orig=0) == (None, "no_originations")
    assert I.cpr(None, 4) == (None, "no_originations")
    assert I.cpr(1.2, 4) == (None, "invalid_share")
    assert I.cpr(-0.1, 4) == (None, "invalid_share")
    assert I.cpr(float("nan"), 4) == (None, "invalid_share")
    assert I.REASONS["no_seasoning"] == "no seasoning (age 0)"
    assert I.REASONS["partial_year"] == "partial year — not annualized"
    assert I.partial_year(2022, date(2022, 9, 30)) and not I.partial_year(2022, date(2022, 12, 31))
    assert not I.partial_year(2021, date(2022, 9, 30))


SYN = sp_of(list(range(2018, 2023)), 2022, {
    2018: (10.0, {2019: 1.0, 2020: 0.9, 2021: 0.81, 2022: 0.29}),   # s(k) = .10, .19, .271, .30 for k = 1..4
    2019: (5.0, {2019: 1.0, 2020: 4.0, 2021: 1.0}),                  # s = .2, 1.0 (k = 1), 1.2 (k = 2: invalid)
    2022: (3.0, {2022: 0.3})})


def test_vintage_cells_hand_computed():
    rows = {r["vintage"]: r for r in I.vintages(SYN, date(2022, 9, 30))}
    assert list(rows) == [2022, 2019, 2018]                                  # newest first
    c = rows[2018]["cells"]
    assert [x["age"] for x in c] == [0, 1, 2, 3, 4]
    assert (c[0]["cpr"], c[0]["reason_text"]) == (None, "no seasoning (age 0)")
    assert c[1]["cpr"] == pytest.approx(0.1, abs=1e-12) and c[2]["cpr"] == pytest.approx(0.1, abs=1e-12)
    assert c[3]["cpr"] == pytest.approx(0.1, abs=1e-12)
    assert (c[4]["cpr"], c[4]["reason"], c[4]["share"]) == (None, "partial_year", pytest.approx(0.3))   # 2022 partial
    c = rows[2019]["cells"]
    assert c[1]["cpr"] == 1.0 and c[1]["reason"] is None                      # s = 1
    assert (c[2]["cpr"], c[2]["reason_text"]) == (None, "invalid share")      # s = 1.2
    assert [x["reason"] for x in rows[2022]["cells"]] == ["no_seasoning"]
    # AsOfDate 31 December: the last year is complete, so the age-4 cell is annualized
    full = {r["vintage"]: r for r in I.vintages(SYN, date(2022, 12, 31))}
    assert full[2018]["cells"][4]["cpr"] == pytest.approx(1 - 0.7 ** 0.25, abs=1e-12)
    # no originations (synthetic: a static pool omits such vintages)
    z = sp_of([2020, 2021, 2022], 2022, {2020: (0.0, {})})
    assert [x["reason"] for x in I.vintages(z, date(2022, 9, 30))[0]["cells"]] == ["no_seasoning", "no_originations",
                                                                                   "partial_year"]


def test_triangle_rows_without_curves_use_the_same_cells():
    """The SBA section's triangle rows carry dollar cells only: s = loan_age.cumulative_mm / orig, = the curve."""
    tri = {"years": SYN["years"], "last_observed_year": 2022,
           "triangle": [{k: v for k, v in r.items() if k not in ("curve_pif", "curve_co")} for r in SYN["vintages"]]}
    a, b = I.vintages(tri, date(2022, 9, 30)), I.vintages(SYN, date(2022, 9, 30))
    for x, y in zip(a, b):
        for cx, cy in zip(x["cells"], y["cells"]):
            assert cx["reason"] == cy["reason"] and (cx["cpr"] == pytest.approx(cy["cpr"], abs=1e-12) if cy["cpr"] is not None
                                                     else cx["cpr"] is None)


def test_pre_2005_indicators_as_the_loan_age_curves():
    sp = sp_of(list(range(2002, 2008)), 2007, {2002: (4.0, {2005: 1.0, 2006: 0.5}), 2003: (2.0, {2005: 0.5}),
                                               2006: (3.0, {2007: 0.3})})
    rows = {r["vintage"]: r for r in I.vintages(sp, date(2007, 9, 30))}
    assert rows[2002]["pre_pif"] and rows[2002]["warn_ages"] == [0, 1, 2]     # 2002 + k < 2005
    assert rows[2003]["warn_ages"] == [0, 1] and not rows[2006]["pre_pif"] and rows[2006]["warn_ages"] == []
    lab = LA.panel(sp, dict(LA.SETTINGS, min_vintages=2, min_loans=0))
    pooled = I.bank_pooled(lab, date(2007, 9, 30))
    for c, f in zip(pooled, lab["flags"]):
        assert (c["warn"], c["info"]) == (f["pif_dated_2005"], f["pre_pif_vintages"])
    assert I.WARN_LABEL == LA.PIF_2005_LABEL and I.PRE_LABEL == LA.PRE_PIF_LABEL


def test_pooled_equals_the_displayed_curve_and_suppression():
    sp = sp_of(list(range(2015, 2023)), 2022, {v: (10.0 + v - 2015, {y: 0.4 + 0.1 * (y - v) for y in range(v + 1, 2023)})
                                               for v in range(2015, 2022)})
    lab = LA.panel(sp, dict(LA.SETTINGS, min_vintages=3))
    pooled = I.bank_pooled(lab, date(2022, 9, 30))
    ages, flags = lab["curves"]["ages"], lab["flags"]
    assert len(pooled) == len(ages)
    for c, a, f in zip(pooled, ages, flags):
        k = a["age"]
        if k == 0:
            assert c["reason"] == "no_seasoning"
        elif f["suppressed"]:
            assert c["cpr"] is None and c["reason_text"] == "not shown: fewer than 3 contributing vintages"
        else:
            assert c["cpr"] == 1 - (1 - a["prepay_pct"]) ** (1 / k) and c["reason"] is None
    assert any(f["suppressed"] for f in flags) and any(c["cpr"] is not None for c in pooled)
    # the partial year is excluded from the approved curve, so no pooled cell is partial
    assert all(c["reason"] != "partial_year" for c in pooled)


def test_display_payload_is_a_copy_and_needs_a_static_pool(monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)   # R-17 is shown only with the approved switch on
    payload = {"criteria": {"as_of": "2022-09-30"}, "static_pool": SYN, "prepayment": {"cumulative": [1]}}
    before = json.dumps(payload)
    shown = I.display_payload(payload)
    assert json.dumps(payload) == before and "implied_cpr" not in payload
    ic = shown["implied_cpr"]
    assert ic["bank"]["pooled"] is None and ic["sba"] is None and ic["as_of"] == "2022-09-30"
    assert shown["static_pool"] is payload["static_pool"] and shown["prepayment"] is payload["prepayment"]
    for x in ({"empty": True}, {"criteria": {}}, {"static_pool": None}, {"static_pool": {"vintages": []}}):
        assert I.display_payload(x) is x


def test_share_within_rounding_of_the_bounds_is_the_bound():
    """A fully paid-off vintage whose summed yearly shares reach 1.0000000000000002 is 100%, not an invalid share."""
    assert I.cpr(1.0000000000000002, 13) == (1.0, None)
    assert I.cpr(1.0, 13) == (1.0, None)
    assert I.cpr(-1e-16, 3) == (0.0, None)
    assert I.cpr(1 + 1e-9, 3) == (None, "invalid_share")
    assert I.cpr(-1e-9, 3) == (None, "invalid_share")


def test_prepayments_cumulative_table_is_unchanged():
    html = (ROOT / "webapp" / "templates" / "dashboard.html").read_text()
    assert ('document.getElementById("t-pp-cum").innerHTML = table(["Vintage", "# of loans", "Original amount", '
            '"Paid in full ($)", "Cumulative prepayment"]\n      .concat(BR ? ["SBA cumulative prepayment"] : []),\n'
            '      PPD.cumulative.slice().reverse().map((r) => ({cls: r.pif_dates_caveat ? "muted" : "", cells: '
            '[esc(yl(r.vintage)), int(r.loans), money(r.orig), money(r.pif), pct(r.cum_pif)]\n'
            '        .concat(BR ? [pct(r.bench_cum_pif)] : [])})));\n  }') in html
    assert "1 July" not in (ROOT / "webapp" / "implied_cpr.py").read_text()


def page_payload(html):
    m = re.search(r'<script id="payload" type="application/json">(.*?)</script>', html, re.S)
    return json.loads(m.group(1).replace("<\\/", "</"))


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_kill_switch_removes_implied_cpr(monkeypatch):
    """R-17 follows the approved-methodology switch: FBX_APPROVED_METHODOLOGY=0 restores the earlier page."""
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", False)
    AN._result_cache.clear(); AN._cre_cache.clear(); AN._bsp_cache.clear()
    try:
        r = client.get("/dashboard", params={"period": P, **UBB, "threshold": "350,000"})
        assert r.status_code == 200 and "implied_cpr" not in page_payload(r.text)
        assert "implied_cpr" not in AN.compute(P, ubb_sel(), 350000)
    finally:
        AN._result_cache.clear(); AN._cre_cache.clear(); AN._bsp_cache.clear()


# ---------------------------------------------------------------- 2. real release (United Business Bank)
@pytest.fixture(scope="module")
def pending():
    """The approved methodology on (production default: loan-age block and SBA section present), pending switch off
    (Q-4 hidden); caches cleared around it."""
    flags = settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY
    settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY = True, False
    AN._result_cache.clear(); AN._cre_cache.clear(); AN._bsp_cache.clear()
    yield
    settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY = flags
    AN._result_cache.clear(); AN._cre_cache.clear(); AN._bsp_cache.clear()


def ubb_sel():
    return GB.resolve(P, UBB["name"], UBB["state"], UBB["cert"])


def recompute(side_sp, years, last, as_of, rows):
    """Independent: s(V, k) = sum of V's pif_mm cells in calendar years <= V + k / orig_mm."""
    by = {r["vintage"]: r for r in rows}
    n = 0
    for v in side_sp:
        V, orig = v["year"], v["orig_mm"]
        got = by[V]["cells"]
        assert len(got) == last - V + 1
        for k, c in enumerate(got):
            s = sum(x for y, x in zip(years, v["pif_mm"]) if y <= V + k) / orig
            assert c["share"] == pytest.approx(s, rel=1e-9, abs=1e-12)
            assert c["warn"] == (V + k < 2005)
            if k == 0:
                assert c["reason"] == "no_seasoning"
            elif V + k == as_of.year:
                assert c["reason"] == "partial_year"
            else:
                assert c["reason"] is None and c["cpr"] == pytest.approx(1 - (1 - s) ** (1 / k), rel=1e-9, abs=1e-12)
                n += 1
        assert by[V]["pre_pif"] == (V < 2005)
    return n


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_ubb_recomputed_from_the_triangle_cells(pending):
    payload = AN.compute(P, ubb_sel(), 350000)
    before = json.dumps(payload, default=str)
    shown = I.display_payload(A.with_loan_age(payload))
    assert json.dumps(payload, default=str) == before and "implied_cpr" not in payload
    ic, as_of = shown["implied_cpr"], date(2026, 9, 30)
    assert ic["as_of"] == "2026-09-30" and ic["last_observed_year"] == 2026
    sp, bsp = payload["static_pool"], payload["benchmark_static_pool"]
    assert recompute(sp["vintages"], sp["years"], 2026, as_of, ic["bank"]["vintages"]) > 500
    assert recompute(bsp["triangle"], bsp["years"], 2026, as_of, ic["sba"]["vintages"]) > 500
    # pooled = 1 - (1 - displayed curve)^(1/k); suppressed points have no CPR
    lab = shown["loan_age"]
    for c, a, f in zip(ic["bank"]["pooled"], lab["curves"]["ages"], lab["flags"]):
        k = a["age"]
        want = None if k == 0 or f["suppressed"] else 1 - (1 - a["prepay_pct"]) ** (1 / k)
        assert c["cpr"] == want and c["warn"] == f["pif_dated_2005"] and c["info"] == f["pre_pif_vintages"]
    sla = bsp["loan_age"]                        # the SBA block is loan_age.panel on the SBA triangle (same shape)
    for c, a, f in zip(ic["sba"]["pooled"], sla["curves"]["ages"], sla["flags"]):
        k = a["age"]
        want = None if k == 0 or f["suppressed"] else 1 - (1 - a["prepay_pct"]) ** (1 / k)
        assert c["cpr"] == want and c["warn"] == f["pif_dated_2005"] and c["info"] == f["pre_pif_vintages"]
    assert len(ic["bank"]["pooled"]) == len(lab["curves"]["ages"]) and len(ic["sba"]["pooled"]) == len(sla["curves"]["ages"])
    # spot values (reconciled figures; see the R-17 report)
    b = {r["vintage"]: r for r in ic["bank"]["vintages"]}
    assert b[2020]["cells"][1]["cpr"] == pytest.approx(0.1087, abs=5e-5)
    assert b[2015]["cells"][5]["cpr"] == pytest.approx(0.1342, abs=5e-5)
    assert ic["bank"]["pooled"][5]["cpr"] == pytest.approx(0.1265, abs=5e-5)
    # SBA pooled at age 5: 0.1005 with N/A and missing NAICS excluded from the industry-matched SBA population (client
    # decision 1, 8 Dec 2026; 379 industries, $284,294mm at age 5). With N/A included it was 0.0881 (380 industries,
    # $321,541mm): pre-FY2000 SBA loans often carry no NAICS code and prepaid little.
    assert ic["sba"]["pooled"][5]["cpr"] == pytest.approx(0.1005, abs=5e-5)


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_dashboard_saved_and_compare_pages_approved(pending):
    r = client.get("/dashboard", params={"period": P, **UBB, "threshold": "350,000"})
    assert r.status_code == 200 and 'id="cpr-card"' in r.text and 'id="t-cpr-sba"' in r.text
    live = page_payload(r.text)["implied_cpr"]
    assert live["bank"]["pooled"] and live["sba"]["pooled"] and live["sba"]["vintages"]
    # saved analysis: the record holds no implied CPR; the page derives the vintage cells from the frozen static pool
    s = client.post("/analyses", data={"token": A.FORM_TOKEN, "period": P, "threshold": "350000", **UBB},
                    follow_redirects=False)
    assert s.status_code == 303, s.text[:500]
    aid = s.headers["location"].rsplit("/", 1)[1]
    rec = SV.load(aid)
    assert "implied_cpr" not in rec["payload"] and "loan_age" not in rec["payload"]
    r = client.get(f"/analyses/{aid}")
    assert r.status_code == 200 and 'id="cpr-card"' in r.text
    saved = page_payload(r.text)["implied_cpr"]
    # the approved loan age is derived from the frozen static pool on the saved page, so the pooled bank row is
    # shown there too (equal to the live one); the SBA section is not stored in saved analyses
    assert saved["bank"]["vintages"] == live["bank"]["vintages"] and saved["bank"]["pooled"] == live["bank"]["pooled"]
    assert saved["sba"] is None
    assert SV.load(aid) == rec
    # Compare Lenders: implied CPR of each lender's displayed pooled curve
    r = client.get("/compare", params=[("period", P), ("threshold", "350000"),
                                       ("l", "CA|57716|United Business Bank"), ("l", "CA|58310|US Metro Bank")])
    assert r.status_code == 200 and 'id="t-la-cpr"' in r.text
    la = A.with_loan_age(AN.compute(P, ubb_sel(), 350000))["loan_age"]
    a5 = la["curves"]["ages"][5]
    assert f"{(1 - (1 - a5['prepay_pct']) ** 0.2) * 100:.2f}%" in r.text
