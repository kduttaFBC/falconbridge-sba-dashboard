"""Client requests of 2026-12-01, Workstream A (Lending Activity): the loans-under-$350,000 KPI (fixed $350,000,
strictly below, raw GrossApproval, by count, denominator = the Lending Activity population, independent of the benchmark
threshold); the five largest industries per origination year (sum of their shares = the existing combined
concentration); the default-status split behind the reconciliation line; horizon-aware drill-down population text."""
import threading
from collections import Counter
from pathlib import Path

import pytest

from webapp import analysis as AN
from webapp import generator_bridge as GB
from webapp import lending_activity as LA

ROOT = Path(__file__).resolve().parents[1]
P = "20260930"
pytestmark = pytest.mark.skipif(not (ROOT / "source_data" / P).exists(), reason="release folder absent")
B, TA, C = GB.B, GB.TA, GB.GC
LENDERS = {"boh": ("Bank of Hope", "CA", "26610"), "metro": ("US Metro Bank", "CA", "58310"),
           "grass": ("Grasshopper Bank National Association", "NY", "59113")}


def activity(key, kind="full", threshold=350000):
    sel = GB.resolve(P, *LENDERS[key])
    return AN.compute(P, sel, threshold, AN.horizon(P, kind))["activity"]


def horizon_rows(key, kind):
    sel = GB.resolve(P, *LENDERS[key])
    ext, _ = AN.bank_data(P, sel)
    return GB.HZ.select_disclosed(ext["rows"], AN.horizon(P, kind))[0]


# ------------------------------------------------------------------------------------------------ A: KPI
@pytest.mark.parametrize("key,kind,want", [("boh", "10y", (1765, 3043, 47)), ("boh", "5y", (651, 1343, 25)),
                                           ("metro", "full", (134, 1009, 5)), ("grass", "full", (115, 459, 88))])
def test_under_350k_kpi_matches_the_reconciled_figures(key, kind, want):
    U = activity(key, kind)["under_350k"]
    assert (U["loans"], U["denominator"], U["exactly_at"]) == want
    assert abs(U["pct"] - 100 * want[0] / want[1]) < 1e-9


def test_under_350k_kpi_definition_against_raw_rows_and_the_small_group():
    rows = horizon_rows("boh", "10y")
    A = activity("boh", "10y")
    g = [float(r["GrossApproval"] or 0) for r in rows]
    assert A["under_350k"]["loans"] == sum(v < 350000 for v in g)                 # strictly below, raw amount
    assert A["under_350k"]["denominator"] == A["totals"]["loans"] == len(rows)     # the Lending Activity population
    small = sum(not TA.is_above(r, 350000) for r in rows)                        # Small group at a $350,000 threshold
    assert A["under_350k"]["loans"] + A["under_350k"]["exactly_at"] == small


@pytest.mark.parametrize("threshold", [0, 1000000])
def test_under_350k_kpi_is_independent_of_the_benchmark_threshold(threshold):
    assert activity("metro", "5y", threshold)["under_350k"] == activity("metro", "5y", 350000)["under_350k"]


# ------------------------------------------------------------------------------------------------ A: top five
@pytest.mark.parametrize("key,kind", [("boh", "10y"), ("boh", "full"), ("metro", "full"), ("grass", "5y")])
def test_top_five_shares_sum_to_the_existing_combined_concentration(key, kind):
    A = activity(key, kind)
    iy = {r["name"]: r["cells"] for r in A["industry_year"]["industries"]}
    for c in A["concentration_by_year"]:
        if not c["gross"]:
            assert c["top"] == []
            continue
        top = c["top"]
        assert 1 <= len(top) <= 5 and len(top) == min(5, c["industries"])
        assert abs(sum(t["share"] for t in top) - c["top5"]) < 1e-12, c["year"]
        assert abs(top[0]["share"] - c["top1"]) < 1e-12
        assert [(-t["gross"], t["name"]) for t in top] == sorted((-t["gross"], t["name"]) for t in top)
        for t in top:                                     # each row is the existing industry x year cell
            cell = iy[t["name"]][str(c["year"])]
            assert (t["loans"], t["gross"]) == (cell["loans"], cell["gross"])
        others = [v[str(c["year"])]["gross"] for n, v in iy.items() if str(c["year"]) in v and n not in {t["name"] for t in top}]
        assert all(o <= top[-1]["gross"] for o in others)


def test_top_five_naics_codes_and_the_not_classified_label():
    A = activity("boh", "10y")
    top = {t["name"]: t["naics"] for c in A["concentration_by_year"] for t in c["top"]}
    assert top["Hotels (except Casino Hotels) and Motels"] == "721110"
    assert top["Full-Service Restaurants"] == "722511"
    assert A["not_classified_label"] == "Not classified (no NAICS code)"


def test_missing_naics_stays_in_the_ranking():
    """Bank of Hope's full history has 1,029 loans without a NAICS code ("N/A"): they are ranked as one industry, as
    in the existing concentration graph, and carry no NAICS code."""
    A = activity("boh", "full")
    cells = next(r["cells"] for r in A["industry_year"]["industries"] if r["name"] == "N/A")
    checked = 0
    for c in A["concentration_by_year"]:
        cell = cells.get(str(c["year"]))
        if not cell or not c["top"]:
            continue
        in_top = [t for t in c["top"] if t["name"] == "N/A"]
        if cell["gross"] >= c["top"][-1]["gross"]:            # large enough to rank: it must be listed
            assert in_top and in_top[0]["naics"] == "", c["year"]
            checked += 1
    assert checked, "no year in which unclassified loans rank among the five largest"


# ------------------------------------------------------------------------------------------------ A: reconciliation
@pytest.mark.parametrize("key,kind", [("boh", "10y"), ("boh", "full"), ("metro", "5y")])
def test_default_status_split_and_event_reconciliation(key, kind):
    A = activity(key, kind)
    E = A["chargeoff_events"]
    D = A["totals"]["default_loans"]
    assert sum(A["default_status_counts"].values()) == D
    assert set(A["default_status_counts"]) <= {"CHGOFF", "CLSLN"}
    assert sum(e["loans"] for e in E["annual"]) + E["undated"]["loans"] + E["date_exceptions"]["loans"] == D
    assert sum(m["default_loans"] for m in A["annual"]) + A["date_exceptions"]["originations"]["default_loans"] == D


def test_bank_of_hope_ten_year_reconciliation_figures():
    A = activity("boh", "10y")
    assert A["totals"]["loans"] == 3043 and A["totals"]["default_loans"] == 104
    assert A["default_status_counts"] == {"CHGOFF": 104}
    ev = {e["period"]: e["loans"] for e in A["chargeoff_events"]["annual"]}
    assert ev == {2018: 2, 2019: 3, 2020: 1, 2021: 14, 2022: 23, 2023: 17, 2024: 11, 2025: 14, 2026: 19}
    assert abs(sum(e["gross_chargeoff"] for e in A["chargeoff_events"]["annual"]) - 11754835.28) < 0.01


# ------------------------------------------------------------------------------------------------ A: drill-down
def test_under_350k_drilldown_reconciles_and_names_the_window():
    from fastapi.testclient import TestClient
    client = TestClient(AN_app())
    name, st, cert = LENDERS["boh"]
    r = client.get("/dashboard/loans", params={"period": P, "name": name, "state": st, "cert": cert,
                                               "threshold": "350000", "horizon": "10y", "dim": "under_350k", "value": "1"})
    assert r.status_code == 200
    j = r.json()
    assert j["totals"]["loans"] == 1765 and j["reconciles"] is True
    assert "approved 2016-10-01 to 2026-09-30" in j["population"] and "all approval years" not in j["population"]
    assert all(float(x["GrossApproval"]) < 350000 for x in j["loans"])


def AN_app():
    from webapp import app as A
    return A.app


def test_population_text():
    assert LA.population_text(None).endswith("all approval years")
    h = AN.horizon(P, "5y")
    t = LA.population_text(h)
    assert "all approval years" not in t and "approved 2021-10-01 to 2026-09-30" in t
