"""F-006 (client decision 15 December 2026): a loan whose PaidInFullDate or ChargeOffDate is earlier than its
FirstDisbursementDate (date level) is excluded from every analysis, lender and SBA benchmark alike, and disclosed.

1. The rule (source_data.exclusion_reason / event_before_disbursement): date level, both dates, unreadable dates never
   trigger it, the earlier reasons keep precedence.
2. Every streaming population applies it: the prepayment release grid and the benchmark static pool grid exclude the
   loans (counted under the new reason) and equal the grids of the remaining loans.
3. Disclosure: the lender reconciliation row, data-quality categories D and E ("Excluded from every analysis").
4. Real release (skipped when absent): no negative estimated opening balance; the -356% / -409% SBA 2016 rates and the
   Unity Bank -0.99% SBA average are gone; lenders without such loans are unchanged."""
import csv
from datetime import date
from pathlib import Path

import pytest

from webapp import benchmark_static_pool as BSP
from webapp import eligibility as EL
from webapp import generator_bridge as GB
from webapp import prepayment as PP

S, C, DQ = GB.S, GB.GC, GB.DQ
AS_OF = date(2026, 9, 30)
R = S.DATE_ORDER_REASON
ROOT = Path(__file__).resolve().parents[1]
P = "20260930"
HAVE = (ROOT / "source_data" / P).exists()


# ---------------------------------------------------------------- 1. the rule
@pytest.mark.parametrize("fd,pif,co,want", [
    ("2020-04-14", "2006-04-30", "", R),            # payoff 14 years before disbursement
    ("2009-05-31", "2009-05-01", "", R),            # same month, one month earlier: still excluded (date level)
    ("2021-02-08", "", "2011-02-28", R),            # charge-off before disbursement
    ("2020-04-14", "2020-04-14", "", None),         # same day: not before
    ("2020-04-14", "2020-04-15", "2021-01-01", None),
    ("2020-04-14", "", "", None),
    ("4/14/2020", "4/30/2006", "", R),              # M/D/YYYY (Excel re-save)
    ("2020-04-14", "not a date", "", None),         # unreadable dates never trigger the rule
    ("not a date", "2006-04-30", "", None),
])
def test_rule_is_date_level_on_payoff_and_charge_off(fd, pif, co, want):
    assert S.exclusion_reason("P I F", fd, pif, co) == want
    assert S.event_before_disbursement(fd, pif, co) is (want is not None)


def test_earlier_reasons_keep_precedence_and_two_argument_calls_are_unchanged():
    assert S.exclusion_reason("CANCLD", "2020-04-14", "2006-04-30") == "LoanStatus = CANCLD"
    assert S.exclusion_reason("", "2020-04-14", "2006-04-30") == "blank LoanStatus"
    assert S.exclusion_reason("COMMIT", "", "2006-04-30") == "blank FirstDisbursementDate"
    assert S.exclusion_reason("P I F", "2020-04-14") is None                      # status / disbursement rule only


# ---------------------------------------------------------------- 2. streaming populations
def loan(fd, gross, pif="", co="", amt=0, status="EXEMPT", ind="X"):
    return {"FirstDisbursementDate": fd, "GrossApproval": str(gross), "PaidInFullDate": pif, "ChargeOffDate": co,
            "GrossChargeOffAmount": str(amt), "LoanStatus": status, "NaicsDescription": ind}


VALID = [loan("2015-03-01", 100, pif="2018-05-01", status="P I F"),
         loan("2016-06-01", 200, co="2019-02-01", amt=50, status="CHGOFF"),
         loan("2017-01-15", 300, ind="Y"),
         loan("2020-02-01", 400, pif="2022-11-01", status="P I F", ind="Y")]
ANOMALOUS = [loan("2020-04-14", 1_000_000, pif="2006-04-30", status="P I F"),     # the UBB / NEB 10y 2016 case
             loan("2021-02-08", 100_000, pif="2011-02-28", status="P I F", ind="Y"),
             loan("2005-03-01", 50_000, co="2004-12-31", amt=40_000, status="CHGOFF")]


def write_release(folder, loans):
    fields = list(dict.fromkeys(list(C.REQUIRED_FIELDS) + [
        "AsOfDate", "BankName", "LoanStatus", "FirstDisbursementDate", "GrossApproval", "PaidInFullDate",
        "ChargeOffDate", "GrossChargeOffAmount", "NaicsDescription"]))
    with open(folder / "FOIA_7a_test.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, restval="")
        w.writeheader()
        for r in loans:
            w.writerow(dict(r, AsOfDate="2026-09-30", BankName="B"))


def test_prepayment_release_grid_excludes_the_loans(tmp_path, monkeypatch):
    write_release(tmp_path, VALID + ANOMALOUS)
    monkeypatch.setattr(PP.C, "CACHE_DIR", tmp_path / "cache")
    PP._RELEASE.clear()
    try:
        rel = PP.release_grid(tmp_path, progress=lambda *_: None)
        assert rel["excluded"] == {R: 3}
        assert rel["industries"] == PP.grid(VALID, AS_OF, key=PP.by_industry)     # exactly the remaining loans
        for keys in (None, ["X"], ["Y"]):
            res = PP.rates(PP.add(rel["industries"], keys), AS_OF)
            assert all(r["opening"] >= 0 for r in res["rows"]), keys              # no negative opening balance
    finally:
        PP._RELEASE.clear()


def test_benchmark_static_pool_grid_excludes_the_loans(tmp_path, monkeypatch):
    write_release(tmp_path, VALID + ANOMALOUS)
    monkeypatch.setattr(BSP.C, "CACHE_DIR", tmp_path / "cache")
    BSP._RELEASE.clear()
    try:
        g = BSP.release_grid(tmp_path, progress=lambda *_: None)
        assert g.meta["excluded"] == {R: 3}
        only = tmp_path / "only_valid"
        only.mkdir()
        write_release(only, VALID)
        monkeypatch.setattr(BSP.C, "CACHE_DIR", tmp_path / "cache2")
        BSP._RELEASE.clear()
        want = BSP.release_grid(only, progress=lambda *_: None)
        assert g.names == want.names == ["X", "Y"] and want.meta["excluded"] == {}
    finally:
        BSP._RELEASE.clear()


# ---------------------------------------------------------------- 3. disclosure
def test_lender_reconciliation_row_and_data_quality_categories():
    assert R in EL.REASON_LABELS and "before FirstDisbursementDate" in EL.REASON_LABELS[R]
    row = dict(loan("2020-04-14", 1_000_000, pif="2006-04-30", status="P I F"), **{S.EXCLUSION_FIELD: R})
    assert EL.detail_of(row) == EL.REASON_LABELS[R]
    cat = {c[0]: c for c in DQ.CATEGORIES}
    for code in ("D", "E"):
        assert cat[code][4] == "Excluded from every analysis; counted and disclosed here"
        assert "Excluded from every analysis" in cat[code][3]
    assert DQ.effect(["E"]).startswith("Excluded from every analysis, lender and SBA benchmark alike")
    assert DQ.effect(["B"]).endswith("event dates out of order are shown as published.")
    assert DQ.DQ_VERSION.startswith("dq-1.2") and DQ.CACHE_VERSION == 5
    # data quality keeps classifying them (status / disbursement rule only), so they are counted and disclosed
    r = {C.F_LOAN_STATUS: "P I F", C.F_FIRST_DISBURSEMENT: "2020-04-14", "ApprovalDate": "2020-03-01",
         "PaidInFullDate": "2006-04-30", "ChargeOffDate": ""}
    assert DQ.classify(r, {"P I F": "PIF"}, AS_OF) == ["E"]


# ---------------------------------------------------------------- 4. real release
def _page(sel, **q):
    from fastapi.testclient import TestClient
    from webapp import app as A
    from tests.test_annual_cpr import page_payload
    r = TestClient(A.app).get("/dashboard", params={"period": P, **sel, "threshold": "350,000", **q})
    assert r.status_code == 200
    return page_payload(r.text)


UBB = {"name": "United Business Bank", "state": "CA", "cert": "57716"}
NEB = {"name": "Northeast Bank", "state": "ME", "cert": "19690"}
UNITY = {"name": "Unity Bank", "state": "NJ", "cert": "33503"}


@pytest.fixture(scope="module")
def production(request):
    from webapp import settings
    flags = settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY, settings.CONSOLIDATED_CRITERIA
    settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY, settings.CONSOLIDATED_CRITERIA = True, True, True
    yield
    settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY, settings.CONSOLIDATED_CRITERIA = flags


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_no_negative_opening_and_the_2016_sba_rate_is_no_rate(production):
    for sel in (UBB, NEB, UNITY):
        for q in ({}, {"horizon": "10y"}, {"horizon": "5y"}, {"horizon": "10y", "seg": "below"}):
            p = _page(sel, **q)
            for side in ("lender", "benchmark"):
                rows = (p["prepayment"].get(side) or {}).get("rows", [])
                assert all(r["opening"] >= 0 for r in rows), (sel["name"], q, side)
                assert all(r["pif_rate"] is None or r["pif_rate"] >= 0 for r in rows), (sel["name"], q, side)
    for sel in (UBB, NEB):
        y = {x["year"]: x for x in _page(sel, horizon="10y")["annual_cpr"]["years"]}
        assert (y[2016]["bank_text"], y[2016]["sba_text"]) == ("no rate", "no rate")       # was -356% / -409%


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_lenders_without_such_loans_keep_their_figures_and_unity_bank_loses_one(production):
    a = _page(UBB, horizon="5y")["annual_cpr"]["average"]
    assert (a["bank_text"], a["sba_text"], a["n"]) == ("5.19%", "5.59%", 4)              # unchanged at 2 dp
    el = _page(UBB)["eligibility"]
    assert R not in [x["reason"] for x in el["exclusions"]] and all(el["checks"].values())
    u = _page(UNITY, horizon="10y")
    ex = {x["reason"]: x["loans"] for x in u["eligibility"]["exclusions"]}
    assert ex.get(R) == 1 and all(u["eligibility"]["checks"].values())
    av = u["annual_cpr"]["average"]
    assert (av["bank_text"], av["sba_text"]) == ("8.80%", "8.79%")                       # SBA was -0.99%
