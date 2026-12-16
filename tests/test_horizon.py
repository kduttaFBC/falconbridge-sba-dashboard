"""Step 4: central analysis-horizon filter (ApprovalDate cohort), resolution, validation and edge cases."""
import os
import tempfile
from array import array
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("FBX_APP_DATA", tempfile.mkdtemp(prefix="fbx_hz_test_"))
from webapp import generator_bridge as GB          # noqa: E402

HZ, TA, B = GB.HZ, GB.TA, GB.B
SEP30, JUN30 = date(2026, 9, 30), date(2026, 6, 30)
SM = {"EXEMPT": "EXEMPT", "CHGOFF": "CHGOFF", "P I F": "P I F", "COMMIT": "COMMIT"}
HAVE = (ROOT / "source_data" / "20260930").exists()


def loan(ad, **kw):
    r = {"ApprovalDate": ad, "ApprovalFiscalYear": "2020", "FirstDisbursementDate": "2020-02-01", "LoanStatus": "EXEMPT",
         "ChargeOffDate": "", "PaidInFullDate": "", "GrossApproval": "100000", "SBAGuaranteedApproval": "75000",
         "GrossChargeOffAmount": "0", "NaicsDescription": "X", "Subprogram": "Guaranty"}
    r.update(kw)
    return r


@pytest.mark.parametrize("kind,as_of,start", [
    ("5y", SEP30, "2021-10-01"), ("10y", SEP30, "2016-10-01"), ("20y", SEP30, "2006-10-01"), ("fy2000", SEP30, "1999-10-01"),
    ("5y", JUN30, "2021-07-01"), ("20y", JUN30, "2006-07-01"),
    ("5y", date(2028, 2, 29), "2023-03-01"),          # 29 February reporting date: 28 Feb + 1 day
])
def test_relative_windows_resolve_from_the_reporting_date(kind, as_of, start):
    h = HZ.resolve(kind, as_of)
    assert (h["start"], h["end"], h["as_of"], h["filter"]) == (start, as_of.isoformat(), as_of.isoformat(), True)


def test_full_history_is_no_filter_and_names_the_earliest_approval():
    h = HZ.resolve("full", SEP30, earliest=date(1990, 10, 1))
    assert h["filter"] is False and h["start"] == "1990-10-01" and h["end"] == "2026-09-30"
    rows = [loan("2020-01-01"), loan(""), loan("not a date"), loan("2030-01-01")]
    assert HZ.select(rows, h) == rows                 # every row, unchanged - including unplaceable approval dates
    assert HZ.resolve(None, SEP30)["kind"] == "full"  # absent = the default


@pytest.mark.parametrize("args,msg", [
    (("bogus",), "Unknown analysis horizon"),
    (("custom", "2012-01-01", "2006-01-01"), "is after the end date"),
    (("custom", "2006-01-01", "2026-10-01"), "cannot be later"),
    (("custom", "2006-01-01", None), "Enter both a start and an end date"),
    (("custom", "2006-1-1", "2010-01-01"), "not a valid date"),
    (("custom", "2006-02-30", "2010-01-01"), "not a valid date"),
    (("5y", "2020-01-01", None), "apply only to a custom range"),
])
def test_invalid_selections_are_rejected_never_reverted(args, msg):
    with pytest.raises(HZ.HorizonError, match=msg):
        HZ.resolve(args[0], SEP30, *args[1:])


def test_custom_end_on_the_reporting_date_and_start_before_any_data_are_valid():
    h = HZ.resolve("custom", SEP30, "1900-01-01", "2026-09-30")
    assert h["start"] == "1900-01-01" and h["end"] == "2026-09-30"


def test_boundaries_are_inclusive():
    h = HZ.resolve("custom", SEP30, "2016-10-01", "2021-09-30")
    rows = [loan("2016-09-30"), loan("2016-10-01"), loan("2021-09-30"), loan("2021-10-01")]
    assert [r["ApprovalDate"] for r in HZ.select(rows, h)] == ["2016-10-01", "2021-09-30"]
    one = HZ.resolve("custom", SEP30, "2016-10-01", "2016-10-01")
    assert len(HZ.select(rows, one)) == 1


def test_h1_missing_or_unreadable_approval_date_is_excluded_and_disclosed():
    h = HZ.resolve("5y", SEP30)
    rows = [loan("2022-01-01"), loan("", GrossApproval="250000"), loan("31/31/2020", GrossApproval="50000")]
    cohort, excl = HZ.select_disclosed(rows, h)
    assert [r["ApprovalDate"] for r in cohort] == ["2022-01-01"]
    assert excl == {"loans": 2, "orig": 300000.0}                     # count and original amount disclosed
    assert rows[1]["ApprovalDate"] == ""                              # never inferred or corrected
    full_rows, none = HZ.select_disclosed(rows, HZ.resolve("full", SEP30))
    assert full_rows == rows and none == {"loans": 0, "orig": 0.0}     # Full history keeps every record


def test_h1_benchmark_excludes_unplaceable_approval_dates_consistently():
    pop = {"industries": ["X"], "ind": array("i", [0, 0]), "year": array("h", [2022, 2022]),
           "gross": array("q", [100, 200]), "co": array("q", [0, 0]), "flags": array("b", [0, 0]),
           "appr": array("i", [date(2022, 1, 1).toordinal(), 0])}           # second loan: no readable ApprovalDate
    w = HZ.ordinal_window(HZ.resolve("5y", SEP30))
    assert sum(r[4] for r in B.group(pop, 350000, w)) == 1 and sum(r[4] for r in B.group(pop, 350000)) == 2


def test_approval_after_reporting_date_is_outside_every_window():
    assert HZ.select([loan("2026-10-05")], HZ.resolve("5y", SEP30)) == []


def test_future_dated_disbursement_keeps_its_date_exception_inside_the_horizon():
    rows = [loan("2026-09-22", FirstDisbursementDate="2026-10-01"), loan("2022-03-01", FirstDisbursementDate="2022-04-01")]
    cohort = HZ.select(rows, HZ.resolve("5y", SEP30))
    assert len(cohort) == 2 and cohort[0]["FirstDisbursementDate"] == "2026-10-01"     # published value kept
    res = TA.compute(cohort, SM, SEP30, 350000, list(range(1991, 2027)), ["X"], ["Guaranty"])
    b = res["blocks"][("full", "total")]
    assert b[("v", TA.DX)]["loans"] == 1 and b[("v", 2022)]["loans"] == 1 and b[("total", "TOTAL")]["loans"] == 2
    assert b[("total", "TOTAL")]["age_excluded"] == 1


def test_benchmark_window_filters_on_approval_date():
    pop = {"industries": ["X", "Y"], "ind": array("i", [0, 0, 1]), "year": array("h", [2020, 2021, 2021]),
           "gross": array("q", [100, 200, 400]), "co": array("q", [0, 0, 0]), "flags": array("b", [0, 0, 0]),
           "appr": array("i", [date(2020, 1, 1).toordinal(), date(2021, 1, 1).toordinal(), date(2021, 6, 1).toordinal()])}
    allrows = B.group(pop, 350000)
    w = HZ.ordinal_window(HZ.resolve("custom", SEP30, "2021-01-01", "2021-12-31"))
    sub = B.group(pop, 350000, w)
    assert sum(r[4] for r in allrows) == 3 and sum(r[4] for r in sub) == 2 and sum(r[7] for r in sub) == 600
    assert B.group(pop, 350000, None) == allrows                     # no window = the existing grouping, unchanged


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_dashboard_horizon_end_to_end_and_full_history_identity():
    from webapp import analysis as AN
    P = "20260930"
    sel = GB.resolve(P, "Bank of Hope", "CA", "26610", None)
    full = AN.compute(P, sel, 350000)
    assert full["criteria"]["horizon"]["kind"] == "full" and full["identity"]["in_horizon"] == full["identity"]["eligible"]
    assert AN.compute(P, sel, 350000, AN.horizon(P, "full"), provisional=False) is \
        AN.compute(P, sel, 350000, provisional=False)                                    # same cached result
    h20 = AN.horizon(P, "20y")
    p20 = AN.compute(P, sel, 350000, h20)
    assert p20["bank"]["full"]["total"]["total"]["loans"] == 18858                   # assessment section 4
    assert p20["identity"]["eligible"] == 37287 and p20["identity"]["in_horizon"] == 18858     # F-006: BoH -1
    assert p20["criteria"]["horizon"]["start"] == "2006-10-01" and p20["criteria"]["as_of"] == "2026-09-30"
    pf = AN.compute(P, sel, 350000, AN.horizon(P, "fy2000"))
    assert pf["bank"]["full"]["total"]["total"] == full["bank"]["fy2000"]["total"]["total"]   # D5: same bank cohort
    p5 = AN.compute(P, sel, 350000, AN.horizon(P, "5y"))
    dq5, dqf = p5["data_quality"]["scopes"], full["data_quality"]["scopes"]
    assert (dq5["selected"]["unique_loans"], dq5["lender"]["unique_loans"], dqf["selected"]["unique_loans"]) == (0, 12, 12)
    assert dq5["release"] == dqf["release"] and not dq5["selected"]["same_as_lender"]     # scopes kept apart
    empty = AN.compute(P, sel, 350000, AN.horizon(P, "custom", "1990-01-01", "1990-06-30"))
    assert empty["empty"] and "bank" not in empty                                    # no figure, never 0%


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_step5_disclosures_and_h2():
    from webapp import analysis as AN
    P = "20260930"
    sel = GB.resolve(P, "Bank of Hope", "CA", "26610", None)
    full = AN.compute(P, sel, 350000)
    d = full["horizon_disclosure"]
    assert "coverage" not in d and d["excluded"]["lender"] == {"loans": 0, "orig": 0.0}
    assert d["undisbursed"]["loans"] >= 0 and "rule" in d["undisbursed"]
    p = AN.compute(P, sel, 350000, AN.horizon(P, "fy2000"))
    hd = p["horizon_disclosure"]
    cov = {v["vintage"]: v for v in hd["coverage"]["vintages"]}
    assert all(0 <= v["coverage"] <= 1 for v in cov.values())
    assert sum(v["in_horizon"] for v in cov.values()) == p["identity"]["in_horizon"]           # every cohort loan placed
    assert sum(v["all"] for v in cov.values()) == p["identity"]["eligible"]
    assert hd["benchmark"]["industries_in_horizon"] <= hd["benchmark"]["industries_all_history"]   # H2 / D4
    assert "D4" in hd["benchmark"]["rule"] and p["benchmark_population"]["industries"] == hd["benchmark"]["industries_in_horizon"]


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_step5_dashboard_route_states():
    from fastapi.testclient import TestClient
    from webapp import app as A
    c = TestClient(A.app)
    base = {"period": "20260930", "name": "Grasshopper Bank National Association", "state": "NY", "threshold": "350000"}
    t = c.get("/dashboard", params=base).text
    assert 'role="tablist"' in t and "Selected period:</strong>" in t and 'value="full" class="chip on"' in t
    assert t.index('value="full"') < t.index('value="5y"')                       # Full history first and default
    t = c.get("/dashboard", params={**base, "horizon": "5y"}).text
    assert "approved 2021-10-01 to 2026-09-30" in t and 'disabled title="Not yet available' not in t
    assert 'name="horizon" value="5y"' in t and "Generate Excel workbook ($350,000, Last 5 years)" in t   # Step 6
    t = c.get("/dashboard", params={**base, "horizon": "custom", "hstart": "2012-01-01", "hend": "2006-01-01"}).text
    assert 'id="herr"' in t and 'role="tablist"' not in t and "is after the end date" in t     # rejected, no fallback
    t = c.get("/dashboard", params={**base, "horizon": "custom", "hstart": "1990-01-01", "hend": "1990-06-30"}).text
    assert 'id="hempty"' in t and 'role="tablist"' not in t and "never 0%" in t
