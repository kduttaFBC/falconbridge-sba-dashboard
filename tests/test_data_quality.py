"""Data-quality exceptions (classification and disclosure only) and the F3 validation rule."""
import os
import tempfile
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("FBX_APP_DATA", tempfile.mkdtemp(prefix="fbx_dq_test_"))
from webapp import analysis as AN                 # noqa: E402
from webapp import generator_bridge as GB         # noqa: E402
from webapp import lending_activity as LA         # noqa: E402

DQ, TA = GB.DQ, GB.TA
AS_OF = date(2026, 9, 30)
SM = {"EXEMPT": "EXEMPT", "CHGOFF": "CHGOFF", "P I F": "P I F", "COMMIT": "COMMIT"}
HAVE_RELEASE = (ROOT / "source_data" / "20260930").exists()


def row(**kw):
    r = {"LoanStatus": "EXEMPT", "ApprovalDate": "2020-01-10", "FirstDisbursementDate": "2020-02-01",
         "ChargeOffDate": "", "PaidInFullDate": "", "GrossApproval": "100000", "ApprovalFiscalYear": "2020"}
    r.update(kw)
    return r


@pytest.mark.parametrize("kw,cats", [
    ({}, []),
    ({"FirstDisbursementDate": "2026-10-01"}, ["A"]),
    ({"FirstDisbursementDate": "2026-09-30", "ApprovalDate": "2026-09-30"}, []),          # on the reporting date: valid
    ({"FirstDisbursementDate": "2020-01-09"}, ["B"]),
    ({"FirstDisbursementDate": "2020-01-10"}, []),                                        # same day as approval: valid
    ({"LoanStatus": "CHGOFF", "ChargeOffDate": "2026-10-22"}, ["C"]),
    ({"LoanStatus": "CHGOFF", "ChargeOffDate": "2020-01-31"}, ["D"]),
    ({"LoanStatus": "P I F", "PaidInFullDate": "2020-01-31"}, ["E"]),
    ({"LoanStatus": "CHGOFF"}, ["F"]),
    ({"PaidInFullDate": "2022-03-31"}, ["G"]),
    ({"FirstDisbursementDate": "2028-06-18", "ApprovalDate": "2003-06-18", "LoanStatus": "P I F",
      "PaidInFullDate": "2005-11-30"}, ["A", "E"]),                                       # the Bank of Hope record
])
def test_classifier_categories(kw, cats):
    assert DQ.classify(row(**kw), SM, AS_OF) == cats


def test_classifier_never_changes_the_record():
    r = row(FirstDisbursementDate="2028-06-18", ApprovalDate="2003-06-18")
    before = dict(r)
    DQ.classify(r, SM, AS_OF)
    DQ.classification(r, SM)
    assert r == before


def test_flags_unique_loans_and_amounts_are_separate():
    loans = [{"categories": ["A", "E"], "orig": 1_330_000.0}, {"categories": ["B"], "orig": 50_000.0}]
    s = DQ.summarize(loans)
    assert (s["flags"], s["unique_loans"], s["unique_orig"], s["loans_in_several_categories"]) == (3, 2, 1_380_000.0, 1)
    assert s["categories"]["A"]["orig"] == s["categories"]["E"]["orig"] == 1_330_000.0
    assert s["overlaps"] == [{"categories": "A + E", "loans": 1}]


def test_classification_discrepancies_distinguish_default_from_any():
    acc = DQ._cls_counter()
    for r in (row(LoanStatus="CHGOFF"), row(PaidInFullDate="2022-03-31"), row(LoanStatus="CHGOFF", ChargeOffDate="2021-01-01")):
        DQ._cls_add(acc, r, SM)
    assert acc["default_discrepancy"] == 1 and acc["any_discrepancy"] == 2 and acc["status_defaulted"] == 2


def test_loan_ref_matches_lending_activity():
    r = row(AsOfDate="2026-09-30", BorrName="X", LocationID="1")
    assert DQ.loan_ref(r) == LA.loan_ref(r)


def test_lender_filter_uses_identity_rule():
    rel = {"loans": [{"bank_name": "B", "bank_state": "CA", "cert": "1", "location_id": "9"},
                     {"bank_name": "B", "bank_state": "CA", "cert": "2", "location_id": "8"},
                     {"bank_name": "B", "bank_state": "NY", "cert": "1", "location_id": "9"}]}
    assert len(DQ.lender_loans(rel, {"bank_name": "B", "bank_state": "CA", "cert": "001", "location_ids": []})) == 1
    assert len(DQ.lender_loans(rel, {"bank_name": "B", "bank_state": "CA", "cert": "", "location_ids": ["8"]})) == 1


def test_f3_result_formula_reports_errors_and_missing_values_as_fail():
    f = GB.TA.result_formula("F7", "G7")
    assert f.startswith('=IF(OR(ISERROR(F7),ISERROR(G7)),"FAIL",')
    reason = GB.TA.reason_formula("F7", "G7", "I7")
    assert "calculation error" in reason and "missing workbook value" in reason


@pytest.mark.skipif(not HAVE_RELEASE, reason="release folder absent")
def test_release_counts_and_dashboard_section():
    sel = GB.resolve("20260930", "Bank of Hope", "CA", "26610", None)
    p = AN.compute("20260930", sel, 350000)
    D = p["data_quality"]
    assert "error" not in D
    rel, lender, chosen = D["scopes"]["release"], D["scopes"]["lender"], D["scopes"]["selected"]
    # independently established by acceptance/data_quality/oracle.py
    assert (rel["flags"], rel["unique_loans"], round(rel["unique_orig"])) == (1721, 1720, 294399875)
    assert D["classification"]["release"]["fy2000"]["default_discrepancy"] == 26
    assert D["classification"]["release"]["fy2000"]["any_discrepancy"] == 27
    assert lender["categories"]["A"]["loans"] == 1 and chosen["same_as_lender"]
    bh = [e for e in D["evidence"] if "A" in e["categories"]][0]
    assert bh["published"]["FirstDisbursementDate"] == "2028-06-18"        # published value retained
    assert bh["categories"] == ["A", "E"] and bh["source"].startswith("FOIA_7a_FY2000_FY2009")
    # F-006 (15 December 2026): the 2028 loan was paid in full (2005) before its disbursement date, so it is excluded
    # from every analysis (category E); data quality still classifies and discloses it (A and E above)
    assert p["bank"]["full"]["total"]["total"]["loans"] == 37287
    X = D["comparison"]
    assert X["previous"] == "20260630" and all("resolved" not in k for k in X["categories"]["A"])


@pytest.mark.skipif(not HAVE_RELEASE, reason="release folder absent")
def test_reports_tab_has_the_panel():
    from fastapi.testclient import TestClient
    from webapp import app as A
    r = TestClient(A.app).get("/dashboard", params={"period": "20260930", "name": "Grasshopper Bank National Association",
                                                    "state": "NY", "threshold": "350000", "tab": "reports"})
    assert r.status_code == 200 and 'id="dq-card"' in r.text and "amount-based" in r.text
