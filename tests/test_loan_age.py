"""Stream B groundwork: pooled cumulative prepayment / loss by loan age (webapp/loan_age.py) on synthetic loans.

a. hand-computed cases for both pooling methods, partial year on / off, vintage range, min_loans flags;
b. one vintage: the pooled curve equals that vintage's static_pool curve_pif / curve_co at every observed age;
c. weighted value at the maximum age = sum(cumulative $) / sum(orig) over the included vintages, = column F totals;
d. a benchmark-shaped input (orig_n present) is accepted.
"""
import random
from datetime import date

import pytest

from webapp import loan_age as LA
from webapp import static_pool as SP


def row(fd, gross=1000000, pif="", co="", amt=0):
    return {"FirstDisbursementDate": fd, "PaidInFullDate": pif, "ChargeOffDate": co, "GrossApproval": str(gross),
            "GrossChargeOffAmount": str(amt), "NaicsDescription": "X"}


ROWS = [row("2020-03-01", pif="2022-05-01"), row("2020-04-01", co="2023-01-01", amt=400000),
        row("2020-05-01", gross=2000000),
        row("2021-01-01", pif="2021-06-01"), row("2021-02-01"),
        row("2023-01-01", pif="2024-03-01"),
        row("2024-01-01"),
        row("2022-01-01", pif="2024-08-01")]          # paid in full after the AsOfDate: a Date exception, in no cell
LOANS = {2020: 3, 2021: 2, 2022: 1, 2023: 1, 2024: 1}
SPOOL = SP.compute(ROWS, ["X"], date(2024, 6, 30), LOANS)


def curve(res, key):
    return [a[key] for a in res["ages"]]


def approx(xs):
    return pytest.approx(xs, abs=1e-15)


def test_hand_computed_weighted_observed_complete_years_only():
    r = LA.pooled_curves(SPOOL)
    assert r["last_observed_year"] == 2024 and r["last_complete_year"] == 2023
    assert curve(r, "vintages") == [[2020, 2021, 2022, 2023], [2020, 2021, 2022], [2020, 2021], [2020]]
    assert curve(r, "orig_mm") == [8, 7, 6, 4] and curve(r, "loans") == [7, 6, 5, 3]
    assert curve(r, "prepay_num_mm") == [1, 1, 2, 1] and curve(r, "loss_num_mm") == [0, 0, 0, 0.4]
    assert r["prepay_curve"] == approx([1 / 8, 1 / 7, 2 / 6, 1 / 4])
    assert r["loss_curve"] == approx([0, 0, 0, 0.1])
    assert all(a["below_min_loans"] for a in r["ages"])                  # default 10: flagged, not dropped
    assert [a["below_min_loans"] for a in LA.pooled_curves(SPOOL, min_loans=6)["ages"]] == [False, False, True, True]


def test_hand_computed_weighted_observed_with_partial_year():
    r = LA.pooled_curves(SPOOL, include_partial=True)
    assert r["last_complete_year"] == 2024
    assert curve(r, "vintages") == [[2020, 2021, 2022, 2023, 2024], [2020, 2021, 2022, 2023], [2020, 2021, 2022],
                                    [2020, 2021], [2020]]
    assert curve(r, "orig_mm") == [9, 8, 7, 6, 4]
    assert r["prepay_curve"] == approx([1 / 9, 2 / 8, 2 / 7, 2 / 6, 1 / 4])
    assert r["loss_curve"] == approx([0, 0, 0, 0.4 / 6, 0.1])


def test_hand_computed_simple_average():
    r = LA.pooled_curves(SPOOL, method="simple_average")
    # vintage curves: 2020 pif [0,0,.25,.25,.25] co [0,0,0,.1,.1]; 2021 pif [.5]*4; 2022 [0]*3; 2023 pif [0,1]
    assert r["prepay_curve"] == approx([(0 + .5 + 0 + 0) / 4, (0 + .5 + 0) / 3, (.25 + .5) / 2, .25])
    assert r["loss_curve"] == approx([0, 0, 0, .1])
    assert r["ages"][2]["vintage_prepay_pct"] == {2020: .25, 2021: .5}
    p = LA.pooled_curves(SPOOL, method="simple_average", include_partial=True)
    assert p["prepay_curve"] == approx([(.5 + 1 * 0) / 5, (.5 + 1) / 4, (.25 + .5) / 3, (.25 + .5) / 2, .25])
    assert p["loss_curve"] == approx([0, 0, 0, .05, .1])
    with pytest.raises(ValueError):
        LA.pooled_curves(SPOOL, method="median")


def test_vintage_range_and_max_age():
    r = LA.pooled_curves(SPOOL, first_vintage=2021)
    assert r["vintages_in_range"] == [2021, 2022, 2023, 2024]
    assert curve(r, "vintages") == [[2021, 2022, 2023], [2021, 2022], [2021]]
    assert r["prepay_curve"] == approx([1 / 4, 1 / 3, 1 / 2])
    r = LA.pooled_curves(SPOOL, first_vintage=2021, last_vintage=2021, method="simple_average", include_partial=True)
    assert curve(r, "vintages") == [[2021]] * 4 and r["prepay_curve"] == approx([.5] * 4)
    assert len(LA.pooled_curves(SPOOL, max_age=1)["ages"]) == 2
    assert LA.pooled_curves(SPOOL, first_vintage=2030)["ages"] == []


def random_rows(seed, vintages, n=60, as_of=date(2026, 9, 30)):
    rnd, out = random.Random(seed), []
    for _ in range(n):
        v = rnd.choice(vintages)
        fd = date(v, rnd.randint(1, 12), 1)
        if fd > as_of:
            continue
        g = rnd.randint(1, 50) * 10000
        pif = co = ""
        amt = 0
        u = rnd.random()
        if u < .4:
            pif = date(rnd.randint(v, as_of.year), rnd.randint(1, 12), 15).isoformat()
        elif u < .6:
            co, amt = date(rnd.randint(v, as_of.year), rnd.randint(1, 12), 15).isoformat(), rnd.randint(1, g)
        out.append(row(fd.isoformat(), g, pif, co, amt))
    return out


@pytest.mark.parametrize("seed", range(5))
def test_single_vintage_equals_its_static_pool_curve(seed):
    sp = SP.compute(random_rows(seed, [2012]), ["X"], date(2026, 9, 30), {2012: 60})
    (v,) = sp["vintages"]
    n = 0
    for method in LA.METHODS:
        for partial in (False, True):
            r = LA.pooled_curves(sp, method=method, include_partial=partial)
            k_max = 2026 - 2012 - (0 if partial else 1)
            assert len(r["ages"]) == k_max + 1
            for k, a in enumerate(r["ages"]):
                assert a["vintages"] == [2012] and a["orig_mm"] == v["orig_mm"]
                assert abs(a["prepay_pct"] - v["curve_pif"][k]) < 1e-12
                assert abs(a["loss_pct"] - v["curve_co"][k]) < 1e-12
                n += 2
    assert n == 2 * 2 * (15 + 14)


@pytest.mark.parametrize("seed", range(5))
def test_weighted_max_age_ties_to_column_f(seed):
    vint = [2008, 2008, 2011, 2015, 2015, 2019, 2023, 2026]
    sp = SP.compute(random_rows(seed, vint, n=200), ["X"], date(2026, 9, 30), {})
    r = LA.pooled_curves(sp, include_partial=True)
    last = r["ages"][-1]
    assert last["age"] == 2026 - 2008 and last["vintages"] == [2008]
    inc = [v for v in sp["vintages"] if v["year"] in last["vintages"]]
    f_p = sum(v["pif_cum"] * v["orig_mm"] for v in inc)                     # column F x column E
    f_c = sum(v["co_cum"] * v["orig_mm"] for v in inc)
    assert abs(last["prepay_num_mm"] - f_p) < 1e-12 and abs(last["loss_num_mm"] - f_c) < 1e-12
    assert abs(last["prepay_pct"] - f_p / sum(v["orig_mm"] for v in inc)) < 1e-12
    # age 0 with the partial year: every vintage; age k: each vintage's own running $ through V+k
    for a in r["ages"]:
        rows = [v for v in sp["vintages"] if v["year"] + a["age"] <= 2026]
        assert a["vintages"] == [v["year"] for v in rows]
        num = sum(v["curve_pif"][a["age"]] * v["orig_mm"] for v in rows)
        assert abs(a["prepay_num_mm"] - num) < 1e-9 and abs(a["orig_mm"] - sum(v["orig_mm"] for v in rows)) < 1e-12
    # the age at which every vintage has reached the as-of year: the all-vintage column F totals
    for v in sp["vintages"]:
        p, c = LA.cumulative_mm(v, sp["years"], 2026)
        assert abs(p - v["pif_cum"] * v["orig_mm"]) < 1e-12 and abs(c - v["co_cum"] * v["orig_mm"]) < 1e-12


def test_benchmark_shaped_input_uses_orig_n():
    sp = SP.compute(ROWS, ["X"], date(2024, 6, 30), LOANS)
    for v in sp["vintages"]:
        v["orig_n"] = 100 * LOANS[v["year"]]                               # benchmark_triangle's extra key
    r = LA.pooled_curves(sp)
    assert curve(r, "loans") == [700, 600, 500, 300] and not any(a["below_min_loans"] for a in r["ages"])
    assert r["prepay_curve"] == LA.pooled_curves(SPOOL)["prepay_curve"]
    assert curve(LA.pooled_curves(sp, loan_counts={2020: 1}), "loans") == [1, 1, 1, 1]
