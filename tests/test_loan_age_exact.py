"""Exact loan-age methodology (FalconBridge workbook tabs CumPrepay_by_LoanAge / CumChgOff_by_LoanAge): age convention,
formulas, exact sums, indicators, population selection (horizon, industries, N/A), dashboard section, CSV download,
kill switch. Cell-by-cell reproduction of the workbook and the independent SBA validation are acceptance scripts
(acceptance/exact_age/); this file needs no confidential workbook. Release-backed tests skip when releases are absent."""
import csv
import io
import json
import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from webapp import analysis as AN
from webapp import app as A
from webapp import generator_bridge as GB
from webapp import loan_age_exact as EX
from webapp import population as POP
from webapp import settings

ROOT = Path(__file__).resolve().parents[1]
P9 = "20260930"
UBB = ("United Business Bank", "CA", "57716")
needs_release = pytest.mark.skipif(not (ROOT / "source_data" / P9).exists(), reason="release folder absent")
client = TestClient(A.app)
Q9 = dict(period=P9, name=UBB[0], state=UBB[1], cert=UBB[2], threshold="350,000")
AS_OF = date(2026, 9, 30)


def row(fd, gross=100000.0, pif=None, co=None, coamt=0.0, naics="Full-Service Restaurants", appr=None, term=120):
    iso = lambda d: d.isoformat() if d else ""                                       # noqa: E731
    return {"FirstDisbursementDate": iso(fd), "PaidInFullDate": iso(pif), "ChargeOffDate": iso(co),
            "ApprovalDate": iso(appr or fd), "NaicsDescription": naics, "GrossApproval": f"{gross:.2f}",
            "GrossChargeOffAmount": f"{coamt:.2f}", "TermInMonths": str(term), "LoanStatus": "P I F" if pif else "CURR"}


def literal(rows, k):
    """The workbook formula, literally (SUMIFS on (date - FD) / 365.25)."""
    den = num_p = num_d = num_a = 0.0
    for r in rows:
        fd = date.fromisoformat(r["FirstDisbursementDate"])
        ba = (AS_OF - fd).days / 365.25
        if not ba >= k:
            continue
        g = float(r["GrossApproval"])
        den += g
        if r["PaidInFullDate"] and (date.fromisoformat(r["PaidInFullDate"]) - fd).days / 365.25 <= k:
            num_p += g
        if r["ChargeOffDate"] and (date.fromisoformat(r["ChargeOffDate"]) - fd).days / 365.25 <= k:
            num_d += g
            num_a += float(r["GrossChargeOffAmount"])
    return (num_p / den, num_d / den, num_a / den) if den else None


# ------------------------------------------------------------------ age convention
def test_age_codes_follow_the_workbook_comparisons():
    fd = date(2016, 1, 1)
    exactly_4 = fd + timedelta(days=1461)                     # 4 * 365.25 days: (d - fd) / 365.25 == 4.0
    assert POP.age_years(fd, exactly_4) == 4.0
    assert POP.age_codes(fd, exactly_4)[0] == 4                      # BA >= 4 holds exactly at 4.0
    assert POP.age_codes(fd, exactly_4 - timedelta(days=1))[0] == 3
    assert POP.age_codes(fd, AS_OF, pif=exactly_4)[1] == 4          # AZ <= 4 holds exactly at 4.0
    assert POP.age_codes(fd, AS_OF, pif=exactly_4 + timedelta(days=1))[1] == 5
    assert POP.age_codes(fd, AS_OF, pif=fd - timedelta(days=30))[1] == 1     # payoff dated before FD: every age
    assert POP.age_codes(fd, AS_OF, pif=fd)[1] == 1
    assert POP.age_codes(date(2026, 10, 5), AS_OF)[0] == -1         # disbursed after the as-of date
    assert POP.age_codes(fd, AS_OF)[1:] == (POP.NONE, POP.NONE)


def test_formulas_match_the_literal_workbook_definition():
    rows = [row(date(2010, 3, 31), 250000, pif=date(2014, 3, 31)),
            row(date(2010, 6, 30), 1000000, co=date(2013, 2, 1), coamt=640000.55),
            row(date(2012, 12, 31), 75000.5, pif=date(2013, 1, 31)),
            row(date(2015, 5, 15), 500000, pif=date(2027, 1, 1)),                     # payoff after the as-of date
            row(date(2024, 9, 30), 300000),
            row(date(2026, 11, 1), 90000)]                                            # date exception
    res = EX.aggregate(POP.LoanTable.from_rows(rows, AS_OF), by=("total", "vintage"))
    tot = res["total"]
    assert tot["loans"] == 6 and tot["orig"] == pytest.approx(2215000.5)
    for a in tot["ages"]:
        p, d, c = literal(rows, a["age"])
        assert (a["cum_prepay"], a["cum_default"], a["cum_gross_co"]) == pytest.approx((p, d, c), abs=1e-15)
        assert a["cpr"] == pytest.approx(1 - (1 - p) ** (1 / a["age"]), abs=1e-15)
        assert a["cdr"] == pytest.approx(1 - (1 - d) ** (1 / a["age"]), abs=1e-15)
    assert tot["ages"][-1]["age"] == 16 and literal(rows, 17) is None              # no loan has reached 17 years
    assert EX.DX in res["vintage"] and res["vintage"][EX.DX]["ages"] == []
    assert sum(v["loans"] for v in res["vintage"].values()) == tot["loans"]
    for k in range(1, 17):                                                            # components add up
        assert sum(next((a["orig"] for a in v["ages"] if a["age"] == k), 0) for v in res["vintage"].values()) == \
            pytest.approx(tot["ages"][k - 1]["orig"])


def test_sums_are_exact_so_a_fully_prepaid_old_group_is_exactly_one():
    """Integer cents: a cumulative share of 1 is exactly 1 (a float residue would turn CPR 100% into ~45%)."""
    rows = [row(date(1990, 1, 31), 0.01 * (i % 97) + 123456.78 * (i % 13 + 1), pif=date(1993, 1, 31))
            for i in range(200)] + [row(date(2020, 1, 31), 9.99e8, pif=date(2021, 1, 1)) for _ in range(50)]
    tot = EX.aggregate(POP.LoanTable.from_rows(rows, AS_OF))["total"]
    old = tot["ages"][-1]
    assert old["age"] == 36 and old["cum_prepay"] == 1.0 and old["cpr"] == 1.0 and old["cum_default"] == 0.0


def test_indicators():
    rows = [row(date(2001, 3, 31), pif=date(2003, 3, 31)), row(date(2008, 3, 31)), row(date(2012, 3, 31)),
            row(date(2015, 3, 31)), row(date(2018, 3, 31)), row(date(2020, 3, 31))]
    ages = EX.aggregate(POP.LoanTable.from_rows(rows, AS_OF))["total"]["ages"]
    by = {a["age"]: a for a in ages}
    assert by[1]["vintages"] == 6 and not by[1]["limited"] and by[10]["vintages"] == 4 and by[10]["limited"]
    assert all(a["small"] for a in ages)                                   # fewer than 10 loans everywhere
    assert by[4]["pif_warn"] and not by[5]["pif_warn"]       # 2001-03-31 + 4 * 365.25 days < 2006-01-01 <= + 5
    assert all(a["pif_info"] for a in ages)
    late = EX.aggregate(POP.LoanTable.from_rows(rows[1:], AS_OF))["total"]["ages"]
    assert not any(a["pif_warn"] or a["pif_info"] for a in late)


# ------------------------------------------------------------------ population selection
def test_select_window_industries_and_na():
    rows = [row(date(2010, 1, 31), naics="A", appr=date(2009, 12, 1)),
            row(date(2012, 1, 31), naics="B", appr=date(2011, 12, 1)),
            row(date(2012, 1, 31), naics="", appr=date(2011, 12, 1)),
            dict(row(date(2012, 1, 31), naics="N/A"), ApprovalDate="")]
    t = POP.LoanTable.from_rows(rows, AS_OF)
    assert t.industries == ["A", "B", "N/A"]
    idx, dis = POP.select(t)
    assert list(idx) == [0, 1, 2, 3] and dis["na"]["loans"] == 0
    idx, dis = POP.select(t, include_na=False)
    assert list(idx) == [0, 1] and dis["na"] == {"loans": 2, "orig": 200000.0}
    w = (date(2011, 1, 1).toordinal(), date(2026, 9, 30).toordinal())
    idx, dis = POP.select(t, w, include_na=True)
    assert list(idx) == [1, 2] and dis["no_approval_date"] == {"loans": 1, "orig": 100000.0}      # rule H1
    assert list(POP.select(t, None, {"A"}, include_na=True)[0]) == [0]
    assert list(POP.select(t, None, {"A", "N/A"}, include_na=False)[0]) == [0]


def test_exact_options():
    assert AN.exact_options() == ("matched", False) and AN.exact_options("all", "1") == ("all", True)
    for bad in (("some", "0"), ("matched", "yes")):
        with pytest.raises(ValueError):
            AN.exact_options(*bad)


def test_release_table_cache_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(POP.C, "CACHE_DIR", tmp_path)
    folder = tmp_path / "20990101"
    folder.mkdir()
    t = POP.LoanTable.from_rows([row(date(2010, 1, 31), 1234.56, co=date(2012, 2, 1), coamt=99.99, naics="X")], AS_OF)
    sig = ["sig"]
    POP._store(folder, t, sig)
    back = POP._load(folder, sig)
    assert back is not None and back.industries == ["X"] and back.as_of == AS_OF
    assert [list(getattr(back, n)) for n, _ in POP.ARRAYS] == [list(getattr(t, n)) for n, _ in POP.ARRAYS]
    assert all(isinstance(getattr(back, n), memoryview) and getattr(back, n).readonly for n, _ in POP.ARRAYS)  # mapped
    assert POP._load(folder, ["other"]) is None


# ------------------------------------------------------------------ release-backed: dashboard, CSV, kill switch
@pytest.fixture
def approved(monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)
    monkeypatch.setattr(settings, "ENABLE_PENDING_METHODOLOGY", False)


def page_payload(text):
    m = re.search(r'<script id="payload" type="application/json">(.*?)</script>', text, re.S)
    return json.loads(m.group(1).replace("<\\/", "</"))


@needs_release
def test_dashboard_section_and_options(approved):
    t = client.get("/dashboard", params=dict(Q9, horizon="fy2000", tab="benchmark")).text
    assert 'id="xa-card"' in t and "exact-loan-age.csv" in t and "/dashboard/exact-loan-age/section?" in t
    stub = page_payload(t)[AN.EXACT_KEY]                               # the page carries no figures: fetched on open
    assert stub["deferred"] and "lender" not in stub and stub["options"] == {"mode": "matched", "include_na": False}
    sec = lambda **o: client.get("/dashboard/exact-loan-age/section", params=dict(Q9, horizon="fy2000", **o)).json()
    x = sec()
    assert x["options"] == {"mode": "matched", "include_na": False}
    tot = x["lender"]["total"]
    assert tot["loans"] == 2116 and round(tot["ages"][4]["cum_prepay"], 6) == 0.450245        # workbook Total, age 5
    assert x["sba"]["disclosure"]["na"]["loans"] > 0
    y = sec(la_ind="all", la_na="1")
    assert y["sba"]["total"]["loans"] == 1414061 > x["sba"]["total"]["loans"]   # workbook benchmark (F-006: -637)
    assert y["lender"] == x["lender"]                                  # options change the SBA benchmark only
    assert client.get("/dashboard", params=dict(Q9, la_ind="some")).status_code == 400
    assert client.get("/dashboard/exact-loan-age/section", params=dict(Q9, la_ind="some")).status_code == 400


@needs_release
def test_csv_download(approved):
    r = client.get("/dashboard/exact-loan-age.csv", params=dict(Q9, horizon="fy2000", la_ind="matched", la_na="1"))
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(r.text)))
    head = next(i for i, x in enumerate(rows) if x and x[0] == "Population")
    body = rows[head + 1:]
    kinds = {(x[0], x[1]) for x in body}
    assert kinds == {("Lender", "Total"), ("Lender", "Vintage"), ("Lender", "Industry"), ("SBA benchmark", "Total")}
    assert len({x[2] for x in body if x[1] == "Industry"}) == 370 - 1          # workbook Table 2 rows less Total
    assert not any("BorrName" in c for x in rows for c in x)
    vint = [x[2] for x in body if x[1] == "Vintage" and x[5] == "1"]
    years = [int(v) for v in vint if v.isdigit()]
    assert years == sorted(years, reverse=True) and vint[:len(years)] == [str(y) for y in years]   # newest first, others after


def test_industry_order_and_rows():
    g = {"B": {"loans": 1, "orig": 5.0, "ages": [{"age": 1, "loans": 1, "cum_prepay": 0.5}]},
         "N/A": {"loans": 9, "orig": 99.0, "ages": []},
         "A": {"loans": 2, "orig": 5.0, "ages": [{"age": 1, "loans": 2, "cum_prepay": 0.25}, {"age": 2, "loans": 1, "cum_prepay": 1.0}]},
         "C": {"loans": 3, "orig": 7.0, "ages": []}}
    assert EX.industry_order(g) == ["C", "A", "B", "N/A"]          # original amount, largest first; name ties; N/A last
    r = EX.industry_rows(g, "cum_prepay")
    assert r[1] == {"name": "A", "loans": 2, "orig": 5.0, "n": [2, 1], "v": [0.25, 1.0]}
    assert EX.industry_rows(g, "loans")[1]["v"] == [2, 1]
    with pytest.raises(ValueError):
        EX.industry_rows(g, "orig")


@needs_release
def test_industry_view_reuses_the_csv_calculation(approved):
    q = dict(Q9, horizon="fy2000")
    t = client.get("/dashboard", params=dict(q, tab="benchmark")).text
    assert 'data-g="industry"' in t and "/dashboard/exact-loan-age/industries?" in t
    res = AN.exact_tables(P9, GB.resolve(P9, *UBB), AN.horizon(P9, "fy2000", None, None))
    ind = res["lender"]["industry"]
    for m in EX.MEASURES:
        r = client.get("/dashboard/exact-loan-age/industries", params=dict(q, m=m))
        assert r.status_code == 200, r.text[:200]
        rows = r.json()["rows"]
        assert len(rows) == 369 and [x["name"] for x in rows] == EX.industry_order(ind)   # workbook Table 2 rows
        for x in rows:
            ages = ind[x["name"]]["ages"]
            assert x["loans"] == ind[x["name"]]["loans"] and x["orig"] == ind[x["name"]]["orig"]
            assert x["v"] == [a["loans" if m == "loans" else m] for a in ages]
    assert rows[0]["name"] == "Hotels (except Casino Hotels) and Motels" and rows[-1]["name"] == "N/A"
    assert client.get("/dashboard/exact-loan-age/industries", params=dict(q, m="orig")).status_code == 400


@needs_release
def test_kill_switch_and_saved_payload(monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", False)
    sel = GB.resolve(P9, *UBB)
    assert AN.EXACT_KEY not in AN.compute(P9, sel, 350000)
    t = client.get("/dashboard", params=dict(Q9, tab="benchmark")).text
    assert 'id="xa-card"' not in t
    assert client.get("/dashboard/exact-loan-age.csv", params=Q9).status_code == 404
    assert client.get("/dashboard/exact-loan-age/industries", params=Q9).status_code == 404
    assert client.get("/dashboard/exact-loan-age/section", params=Q9).status_code == 404
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)
    assert AN.EXACT_KEY not in AN.compute(P9, sel, 350000, provisional=False)    # saved / audited payload
