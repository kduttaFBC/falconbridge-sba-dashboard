"""R-17 Implied CPR by loan age (webapp/implied_cpr.py), revised specification of 8 Dec 2026. Since the Static Pool
simplification (client request 16 December 2026) the per-vintage dashboard card is removed (its functions vintages /
sba_pooled / panel with it); the pooled rows remain in Compare Lenders and are tested here.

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


def test_display_payload_no_longer_derives_the_per_vintage_card(monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)
    payload = {"criteria": {"as_of": "2022-09-30"}, "static_pool": SYN, "prepayment": {"cumulative": [1]}}
    before = json.dumps(payload)
    shown = I.display_payload(payload)
    assert json.dumps(payload) == before and "implied_cpr" not in shown and "loan_age" not in shown
    assert not any(hasattr(I, f) for f in ("vintages", "sba_pooled", "panel"))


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


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_ubb_pooled_rows_from_the_displayed_curve(pending):
    """Compare Lenders' R-17 rows: 1 - (1 - displayed pooled curve)^(1/k), suppressed points without a CPR."""
    payload = AN.compute(P, ubb_sel(), 350000)
    before = json.dumps(payload, default=str)
    lab = A.with_loan_age(payload)["loan_age"]
    pooled = I.bank_pooled(lab, date(2026, 9, 30))
    assert json.dumps(payload, default=str) == before
    for c, a, f in zip(pooled, lab["curves"]["ages"], lab["flags"]):
        k = a["age"]
        want = None if k == 0 or f["suppressed"] else 1 - (1 - a["prepay_pct"]) ** (1 / k)
        assert c["cpr"] == want and c["warn"] == f["pif_dated_2005"] and c["info"] == f["pre_pif_vintages"]
    assert len(pooled) == len(lab["curves"]["ages"])
    assert pooled[5]["cpr"] == pytest.approx(0.1265, abs=5e-5)          # reconciled figure (R-17 report)


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_dashboard_saved_and_compare_pages_approved(pending):
    r = client.get("/dashboard", params={"period": P, **UBB, "threshold": "350,000"})
    assert r.status_code == 200 and 'id="cpr-card"' not in r.text and "implied_cpr" not in page_payload(r.text)
    s = client.post("/analyses", data={"token": A.FORM_TOKEN, "period": P, "threshold": "350000", **UBB},
                    follow_redirects=False)
    assert s.status_code == 303, s.text[:500]
    aid = s.headers["location"].rsplit("/", 1)[1]
    rec = SV.load(aid)
    assert "implied_cpr" not in rec["payload"] and "loan_age" not in rec["payload"]
    r = client.get(f"/analyses/{aid}")
    assert r.status_code == 200 and 'id="cpr-card"' not in r.text and "implied_cpr" not in page_payload(r.text)
    assert SV.load(aid) == rec
    # Compare Lenders: implied CPR of each lender's displayed pooled curve
    r = client.get("/compare", params=[("period", P), ("threshold", "350000"),
                                       ("l", "CA|57716|United Business Bank"), ("l", "CA|58310|US Metro Bank")])
    assert r.status_code == 200 and 'id="t-la-cpr"' in r.text
    la = A.with_loan_age(AN.compute(P, ubb_sel(), 350000))["loan_age"]
    a5 = la["curves"]["ages"][5]
    assert f"{(1 - (1 - a5['prepay_pct']) ** 0.2) * 100:.2f}%" in r.text
