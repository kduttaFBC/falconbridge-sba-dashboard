"""SBA benchmark static pool (webapp/benchmark_static_pool.py, Stream C groundwork).

1. Equivalence: the grid path (streamed CSV and lender rows) gives static_pool.compute's result, every cell, for all
   industries and for an industry subset (Sector_Pick, excluded_loans), including the F4 Date exceptions.
2. Additivity: the sum over all industries equals the grid with no industry key.
3. Cache: written once, reloaded with identical content, rebuilt when the source files change.
"""
import csv
import os
from datetime import date

import pytest

from webapp import benchmark_static_pool as BSP
from webapp import generator_bridge as GB
from webapp import static_pool as SP

AS_OF = date(2026, 6, 30)


def loan(fd, gross, pif="", co="", amt=0, status="EXEMPT", ind="X"):
    return {"FirstDisbursementDate": fd, "GrossApproval": str(gross), "PaidInFullDate": pif, "ChargeOffDate": co,
            "GrossChargeOffAmount": str(amt), "LoanStatus": status, "NaicsDescription": ind}


LOANS = [
    loan("2020-03-01", 100000, pif="2022-05-01", status="P I F"),
    loan("2020-06-01", 200000.5, co="2023-02-01", amt=50000.25, status="CHGOFF"),
    loan("2021-01-15", 300000, pif="2021-11-01", status="P I F", ind="Y"),        # paid off in its vintage year
    loan("2022-02-01", 400000, ind="Y"),
    loan("2026-10-15", 700000, ind="Y"),                                          # disbursed after the AsOfDate
    loan("2027-01-15", 50000, pif="2026-03-01", ind="Z"),                         # after the AsOfDate, year 2027
    loan("2026-08-01", 60000, co="2026-09-01", amt=1000, status="CHGOFF"),        # late row, late charge-off
    loan("2023-01-01", 500000, pif="2026-12-01", status="P I F"),                 # payoff after the AsOfDate
    loan("2019-05-01", 80000, co="2027-01-01", amt=7000, status="CHGOFF", ind="Z"),   # charge-off after the AsOfDate
    loan("1990-06-01", 90000, pif="2005-01-01", status="P I F", ind="Y"),         # vintage before 1991: in no row
    loan("2005-03-03", 10000, pif="2004-12-31", status="P I F", ind="Z"),         # payoff before disbursement
    loan("2010-07-07", 25000, status="COMMIT", ind="N/A"),                        # not counted in "loans"
    loan("8/15/2011", 33000.33, co="3/1/2015", amt=12000.11, status="CHGOFF", ind="N/A"),   # Excel dates
    loan("2024-04-04", 0, co="2025-01-01", amt=0, status="CHGOFF", ind="Y"),      # zero amounts still counted
]
EXCLUDED = [loan("2021-05-05", 900, status="CANCLD"), loan("", 800, status="COMMIT"), loan("2020-01-01", 5, status="")]
# F-006 (client decision 15 December 2026): a payoff or charge-off dated before the first disbursement excludes the loan
# from every population; two of LOANS are such loans (2005-03-03 paid 2004-12-31; 2027-01-15 paid 2026-03-01)
KEPT = [r for r in LOANS if not GB.S.event_before_disbursement(r["FirstDisbursementDate"], r["PaidInFullDate"],
                                                                r["ChargeOffDate"])]


def write_release(folder, loans):
    fields = list(dict.fromkeys(list(GB.GC.REQUIRED_FIELDS) + list(LOANS[0]) + ["AsOfDate", "BankName"]))
    with open(folder / "FOIA_7a_test.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, restval="")
        w.writeheader()
        for r in loans:
            w.writerow(dict(r, AsOfDate="2026-06-30", BankName="B"))


def close(a, b):
    if isinstance(a, list):
        return isinstance(b, list) and len(a) == len(b) and all(close(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return isinstance(b, dict) and set(a) == set(b) and all(close(a[k], b[k]) for k in a)
    if isinstance(a, float) or isinstance(b, float):
        return a is not None and b is not None and abs(a - b) <= 1e-12 * max(1.0, abs(b))
    return a == b


def same_as_static_pool(got, want):
    """Every key static_pool returns, cell by cell; returns the number of cells compared."""
    n = 0
    for k, v in want.items():
        if k == "vintages":
            assert [x["year"] for x in got[k]] == [x["year"] for x in v]
            for a, b in zip(got[k], v):
                for f in b:
                    assert close(a[f], b[f]), (a["year"], f, a[f], b[f])
                    n += len(b[f]) if isinstance(b[f], list) else 1
        elif isinstance(v, dict) and k == "date_exceptions":         # the grid adds counts to this dict
            assert close({f: got[k][f] for f in v}, v), (k, got[k], v)
            n += sum(len(x) if isinstance(x, list) else 1 for x in v.values())
        else:
            assert close(got[k], v), (k, got[k], v)
            n += 1
    return n


def loans_by_vintage(rows):
    out = {}
    for r in rows:
        d = GB.S.parse_date(r["FirstDisbursementDate"])
        if d <= AS_OF and r["LoanStatus"] != "COMMIT":
            out[d.year] = out.get(d.year, 0) + 1
    return out


@pytest.fixture
def release(tmp_path, monkeypatch):
    write_release(tmp_path, LOANS + EXCLUDED)
    monkeypatch.setattr(BSP.C, "CACHE_DIR", tmp_path / "cache")
    BSP._RELEASE.clear()
    yield tmp_path
    BSP._RELEASE.clear()


def test_streamed_grid_equals_static_pool_all_and_subset(release):
    g = BSP.release_grid(release, progress=lambda *_: None)
    assert g.meta["excluded"] == {"LoanStatus = CANCLD": 1, "blank FirstDisbursementDate": 1, "blank LoanStatus": 1,
                                  GB.S.DATE_ORDER_REASON: 2}
    assert len(LOANS) - len(KEPT) == 2
    assert g.names == ["N/A", "X", "Y", "Z"] and g.meta["inexact_amounts"] == 0 and g.as_of == AS_OF
    labels = ["X", "Y", "Z", "N/A"]
    vl = loans_by_vintage(KEPT)
    n = same_as_static_pool(BSP.benchmark_triangle(g, None), SP.compute(KEPT, labels, AS_OF, vl))
    assert n > 1000
    for subset in (["Y"], ["X", "Z"], ["N/A"], ["Y", "missing"]):
        rows = [r for r in KEPT if r["NaicsDescription"] in subset]
        want = SP.compute(KEPT, subset, AS_OF, loans_by_vintage(rows))
        got = BSP.benchmark_triangle(g, subset)
        same_as_static_pool(got, want)
        assert got["excluded_loans"] == want["excluded_loans"]
    assert BSP.benchmark_triangle(g, ["Y", "missing"])["population"]["industries_missing"] == ["missing"]
    # hand checks: the Date exceptions row and column, the 1990 vintage in no row, cents kept exactly
    full = BSP.benchmark_triangle(g)
    dx = full["date_exceptions"]
    assert dx["orig_mm"] == pytest.approx(0.76) and dx["co_after_as_of_mm"] == pytest.approx(0.001)   # 2027 loan excluded
    assert dx["pif_mm"][2026 - 1991] == pytest.approx(0.0) and dx["orig_n"] == 2
    v = {x["year"]: x for x in full["vintages"]}
    assert 1990 not in v and v[2019]["co_after_as_of_mm"] == pytest.approx(0.007) and v[2019]["co_mm"] == [0.0] * 36
    assert v[2020]["orig_mm"] * 1e6 == pytest.approx(300000.5, abs=1e-6)
    assert v[2020]["co_mm"][2023 - 1991] * 1e6 == pytest.approx(50000.25)
    assert v[2020]["co_orig_mm"][2023 - 1991] * 1e6 == pytest.approx(200000.5) and v[2020]["co_n"][2023 - 1991] == 1
    # a vintage with no original amount is omitted (static_pool's rule); its zero-amount charge-off is still counted
    assert 2024 not in v and BSP.totals(g)["co"][(2024 - 1991) * 36 + 2025 - 1991] == [0, 1, 0]
    assert v[2010]["loans"] == 0 and v[2010]["orig_n"] == 1
    assert 2005 not in v                                          # payoff before disbursement: excluded (F-006)


def test_lender_rows_path_equals_streamed_path(release):
    g = BSP.release_grid(release, progress=lambda *_: None)
    r = BSP.grid_from_rows(KEPT, AS_OF)
    assert r.names == g.names and r.arrays == g.arrays
    for subset in (None, ["X"], ["Y", "Z"]):
        assert BSP.benchmark_triangle(r, subset) == BSP.benchmark_triangle(g, subset)


def test_additivity_sum_of_industries_equals_unkeyed_grid(release):
    g = BSP.release_grid(release, progress=lambda *_: None)
    one = BSP.grid_from_rows(KEPT, AS_OF, key=lambda r: "")
    assert one.names == [""]
    a, b = BSP.totals(g), BSP.totals(one)
    assert a["vec"] == b["vec"] and a["pif"] == b["pif"] and a["co"] == b["co"]
    whole = BSP.benchmark_triangle(one, None)
    assert BSP.benchmark_triangle(g, None) == whole
    # the same through the streaming consumers
    by, total = BSP.stream(release, [(None, None), (None, lambda row, ix: "")], progress=lambda *_: None)
    assert by.arrays == g.arrays and BSP.totals(total)["co"] == a["co"] and BSP.totals(total)["vec"] == a["vec"]


def test_streaming_select_reproduces_a_subpopulation(release):
    sel = lambda row, ix: row[ix["NaicsDescription"]] in ("Y", "Z")               # noqa: E731
    (sub,) = BSP.stream(release, [(sel, None)], progress=lambda *_: None)
    rows = [r for r in KEPT if r["NaicsDescription"] in ("Y", "Z")]
    same_as_static_pool(BSP.benchmark_triangle(sub, ["Y", "Z"]),
                        SP.compute(rows, ["Y", "Z"], AS_OF, loans_by_vintage(rows)))


def test_cache_roundtrip_and_invalidation(release):
    g = BSP.release_grid(release, progress=lambda *_: None)
    path = BSP._grid_path(release)
    assert path.exists() and not list(path.parent.glob("*.tmp"))
    BSP._RELEASE.clear()
    calls = []
    again = BSP.release_grid(release, progress=calls.append)
    assert calls == [] and again.arrays == g.arrays and again.names == g.names and again.meta == g.meta
    # a changed source file is rebuilt
    BSP._RELEASE.clear()
    write_release(release, LOANS[:3])
    st = (release / "FOIA_7a_test.csv").stat()
    os.utime(release / "FOIA_7a_test.csv", (st.st_atime, st.st_mtime + 5))
    fresh = BSP.release_grid(release, progress=calls.append)
    assert calls and fresh.names == ["X", "Y"]
    # a damaged cache file is ignored (rebuilt), never an error
    BSP._RELEASE.clear()
    path.write_bytes(b"garbage")
    assert BSP.release_grid(release, progress=lambda *_: None).names == ["X", "Y"]


def test_static_pool_result_helper_is_the_compute_output():
    """static_pool.compute now returns static_pool.result(...); the existing static pool test values are unchanged."""
    row = lambda fd, pif="", co="", amt="0": {"FirstDisbursementDate": fd, "PaidInFullDate": pif, "ChargeOffDate": co,  # noqa: E731
                                              "GrossApproval": "1000000", "GrossChargeOffAmount": amt,
                                              "NaicsDescription": "X"}
    rows = [row("2020-03-01", pif="2022-05-01"), row("2020-04-01", co="2023-01-01", amt="400000"), row("2024-01-01"),
            row("2021-01-01", pif="2021-06-01"), row("2020-01-01")]
    sp = SP.compute(rows, ["X"], date(2024, 6, 30), {})
    v = {x["year"]: x for x in sp["vintages"]}
    assert v[2020]["curve_co"] == [0, 0, 0, 0.4 / 3, 0.4 / 3]
    g = BSP.grid_from_rows([dict(r, LoanStatus="EXEMPT") for r in rows], date(2024, 6, 30))
    same_as_static_pool(BSP.benchmark_triangle(g, ["X"], vintage_loans={}), sp)
