"""Annual Implied CPR graph and Average Implied CPR (client approvals 14 and 15 December 2026; webapp/implied_cpr.annual,
rules C-11 and C-12; the N input, rule C-13, is tested in test_average_n_input.py).

The rate is the approved annual paid-in-full rate (prepayment.rates: original amount paid in full in the calendar
year / estimated opening balance) of a FIXED population: the lender's full available history under the analysis's
segment / threshold / N/A criteria, and its industry-matched SBA benchmark. The analysis horizon selects only the
calendar years shown (Last 5 / 10 / 20 years: that many years; FY2000 onward: from 2000; a custom range: its
calendar years; Full history: every year; never before 2006), so a year's rate is identical under every
horizon. Average Implied CPR = 1 - [product(1 - annual rate)]^(1/N) over the N completed years of the horizon with a
rate for both sides (the partial reporting year is shown, never averaged; a custom range averages its whole years).
Checked here: identity with the approved calculation; displayed years; partial year (observed, not annualized); missing
rates (never 0%) vs genuine zeros; pre-2006 years never shown; cross-horizon consistency; independent spot values for
United Business Bank; saved analyses (recalculated only from a verified source; record unchanged); kill switch; other
sections unchanged (the prepayment section keeps the horizon cohort)."""
import json
import inspect
import math
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from webapp import analysis as AN
from webapp import app as A
from webapp import implied_cpr as I
from webapp import saved as SV
from webapp import settings

ROOT = Path(__file__).resolve().parents[1]
P = "20260930"
HAVE = (ROOT / "source_data" / P).exists()
UBB = {"name": "United Business Bank", "state": "CA", "cert": "57716"}
client = TestClient(A.app)


def row(y, rate, partial=False, months=12, caveat=None):
    return {"year": y, "pif_rate": rate, "partial": partial, "months": months,
            "pif_dates_caveat": y < 2006 if caveat is None else caveat}


def sec(bank, sba=None, as_of="2026-09-30", note=None):
    return {"available": True, "as_of": as_of, "lender": {"rows": bank},
            "benchmark": {"rows": sba} if sba is not None else None, "benchmark_note": note}


HZ5, HZ10, HZ20, FULL, FY = ({"kind": k, "filter": k != "full"} for k in ("5y", "10y", "20y", "full", "fy2000"))


def custom(start, end):
    return {"kind": "custom", "filter": True, "start": start, "end": end}


@pytest.fixture
def approved(monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)


BANK = [row(y, 0.10 + (y - 2000) / 1000) for y in range(2000, 2026)] + [row(2026, 0.0921, True, 9)]
SBA = [row(y, 0.12) for y in range(2000, 2026)] + [row(2026, 0.0751, True, 9)]


def by_year(y):
    return {r["year"]: r["pif_rate"] for r in BANK}[y]


def y_partial(a):
    return [y for y in a["years"] if y["partial"]][0]


# ---------------------------------------------------------------- 1. display rules (synthetic sections)
def geo(rates):
    """Independent Average Implied CPR: 1 - [product(1 - r)]^(1/N)."""
    return 1 - math.prod(1 - r for r in rates) ** (1 / len(rates))


def test_average_formula_on_the_clients_worked_arithmetic():
    """The geometric average on the client's worked arithmetic of 15 December 2026 (five rates -> 16.13%). The client
    later withdrew it as a UBB reference value (it used full-history rates; rule C-12 uses the horizon's loans)."""
    rates = [0.1261, 0.1413, 0.1698, 0.2198, 0.1464]
    a = I.annual(sec([row(2021 + i, r) for i, r in enumerate(rates)], [row(2021 + i, .1) for i in range(5)],
                     as_of="2025-12-31"), HZ5)["average"]
    assert a["n"] == 5 and a["period"] == "2021 to 2025" and a["bank_text"] == "16.13%"
    assert math.isclose(a["bank"], geo(rates), rel_tol=1e-15) and round(a["bank"] * 100, 4) == 16.1334
    assert a["formula"] == "1 − [product of (1 − Annual Implied CPR)]^(1/N)"


def test_horizon_selects_only_the_years_shown_and_rates_are_the_sections_own(approved):
    s = sec(BANK, SBA)
    by = {r["year"]: r["pif_rate"] for r in BANK}
    out = {k: I.annual(s, h) for k, h in (("5", HZ5), ("10", HZ10), ("20", HZ20), ("full", FULL), ("fy", FY),
                                           ("c", custom("2010-03-01", "2015-06-30")), ("none", None))}
    # graph years (completed years + the partial reporting year) and averaged years (completed years only)
    span = {"5": (2021, 2026), "10": (2016, 2026), "20": (2006, 2026), "full": (2006, 2026), "fy": (2006, 2026),
            "c": (2011, 2014), "none": (2006, 2026)}
    avg = {"5": (2021, 2025), "10": (2016, 2025), "20": (2006, 2025), "full": (2006, 2025), "fy": (2006, 2025),
           "c": (2011, 2014), "none": (2006, 2025)}
    for k, a in out.items():
        assert [y["year"] for y in a["years"]] == list(range(span[k][0], span[k][1] + 1)), k
        assert all(y["bank"] is by[y["year"]] for y in a["years"])      # identity: the same floats under every horizon
        assert a["average"]["years"] == list(range(avg[k][0], avg[k][1] + 1)), k
        assert [y["year"] for y in a["years"] if y["in_average"]] == a["average"]["years"]
    assert out["fy"]["requested"] == [2000, 2026] and out["c"]["average"]["period"] == "2011 to 2014"


def test_every_horizon_shows_its_own_calendar_years_and_average(approved):
    """Each horizon option controls the years shown and its Average Implied CPR (completed years; owner decision 15
    December 2026); the annual rates of overlapping years are identical (same object) whatever the horizon."""
    s = sec(BANK, SBA)
    hs = {"5y": HZ5, "10y": HZ10, "20y": HZ20, "full": FULL, "fy2000": FY, "c-early": custom("1995-01-01", "2008-12-31"),
          "c-mid": custom("2012-07-15", "2019-02-01"), "c-now": custom("2024-01-01", "2026-09-30"),
          "c-whole": custom("2012-01-01", "2019-12-31")}
    got = {k: I.annual(s, h) for k, h in hs.items()}
    assert (got["c-early"]["first"], got["c-early"]["last"], got["c-early"]["average"]["n"]) == (2006, 2008, 3)
    assert (got["c-mid"]["first"], got["c-mid"]["last"], got["c-mid"]["average"]["period"]) == (2013, 2018, "2013 to 2018")
    assert got["c-whole"]["average"]["period"] == "2012 to 2019"
    assert [y["label"] for y in got["c-now"]["years"]] == ["2024", "2025", "2026 (Jan–Sep)"]
    assert got["c-now"]["average"]["years"] == [2024, 2025]
    seen = {}
    for k, a in got.items():
        for y in a["years"]:
            assert seen.setdefault(y["year"], (y["bank"], y["sba"], y["bank_text"], y["sba_text"])) == \
                (y["bank"], y["sba"], y["bank_text"], y["sba_text"]), (k, y["year"])
        av, yrs = a["average"], [y for y in a["years"] if y["in_average"]]
        assert not any(y["partial"] for y in yrs) and av["n"] == len(yrs)
        assert av["bank"] == 1 - math.prod(1 - y["bank"] for y in yrs) ** (1 / len(yrs))   # full precision, both sides
        assert av["sba"] == 1 - math.prod(1 - y["sba"] for y in yrs) ** (1 / len(yrs))
        assert math.isclose(av["bank"], geo([y["bank"] for y in yrs]), rel_tol=1e-12)
        assert av["bank_text"] == f"{I._shown(av['bank'])}%"                              # only the display is rounded
    assert got["full"]["average"]["bank"] == got["fy2000"]["average"]["bank"] == got["20y"]["average"]["bank"]


def test_custom_range_shows_only_years_wholly_inside_it(approved):
    """Owner decision 15 December 2026 (F-005): a custom range shows only the calendar years wholly inside it, and the
    partial reporting year only when its whole observed period (1 January to the AsOfDate) is inside; a year partly
    inside is never shown; with nothing to show the card explains (never an empty chart, never 0%)."""
    s = sec(BANK, SBA)
    def yrs(a, b):
        r = I.annual(s, custom(a, b))
        return None if r.get("unavailable") else ([y["year"] for y in r["years"]], r["average"].get("years"))
    assert yrs("2015-07-01", "2019-06-30") == ([2016, 2017, 2018], [2016, 2017, 2018])
    assert yrs("2024-01-01", "2026-06-30") == ([2024, 2025], [2024, 2025])          # Jul-Sep 2026 not covered
    assert yrs("2024-01-01", "2026-09-30") == ([2024, 2025, 2026], [2024, 2025])    # whole observed 2026: shown, not averaged
    assert yrs("2023-06-01", "2026-09-30") == ([2024, 2025, 2026], [2024, 2025])
    assert yrs("2016-01-01", "2016-12-31") == ([2016], [2016])
    only26 = I.annual(s, custom("2026-01-01", "2026-09-30"))
    assert [y["year"] for y in only26["years"]] == [2026] and only26["average"]["available"] is False
    assert "whole completed calendar year" in only26["average"]["reason"]
    for a, b in (("2016-03-15", "2016-12-31"), ("2026-03-01", "2026-09-30"), ("2020-05-01", "2020-11-30")):
        un = I.annual(s, custom(a, b))
        assert set(un) == {"title", "unavailable"} and un["unavailable"].startswith(f"The selected range ({a} to {b}) "
                                                                                     "contains no whole calendar year")
        assert "nor the whole observed period of 2026 (January 1 to September 30)" in un["unavailable"]
    for h in (HZ5, HZ10, HZ20, FULL, FY):                     # the other horizons are unchanged
        assert I.annual(s, h)["years"][-1]["partial"] is True


def test_2006_limit_disclosed_whenever_the_horizon_reaches_before_it(approved):
    s = sec(BANK, SBA)
    for h in (FULL, FY, custom("1995-01-01", "2008-12-31")):
        notes = I.annual(s, h)["notes"]
        hit = [n for n in notes if n.startswith("Years before 2006 are not shown")]
        assert len(hit) == 1 and I.RELIABLE_FROM_NOTE in hit[0] and "Average Implied CPR start in 2006" in hit[0], h
        assert "no paid-in-full date before May 2005" in hit[0] and "2006 is the first year" in hit[0]
    for h in (HZ5, HZ10, custom("2010-01-01", "2012-12-31")):
        assert not any("Years before 2006" in n for n in I.annual(s, h)["notes"]), h
    # a custom range that ends before 2006: no year can be shown; the card says why (never an empty chart, never 0%)
    un = I.annual(s, custom("1995-01-01", "2004-12-31"))
    assert un == {"title": "Annual Implied CPR",
                  "unavailable": "The selected horizon covers 1995–2004, before 2006. " + I.RELIABLE_FROM_NOTE}
    p = I.display_payload({"criteria": {"horizon": custom("1995-01-01", "2004-12-31")}, "prepayment": s})
    assert p["annual_cpr"] == un


def test_years_before_2006_are_never_shown(approved):
    a = I.annual(sec(BANK[:16], SBA[:16], as_of="2015-12-31"), HZ20)
    assert [y["year"] for y in a["years"]] == list(range(2006, 2016)) and a["average"]["n"] == 10
    assert any(n.startswith("Years before 2006 are not shown") for n in a["notes"])
    assert "Average of 10 completed years (2006 to 2015), not 20: the completed years with a rate in the selected " \
           "horizon." in a["average"]["notes"]


def test_average_excludes_the_partial_year_which_stays_on_the_graph(approved):
    a = I.annual(sec(BANK, SBA), HZ5)
    av, yrs = a["average"], a["years"]
    done = [y for y in yrs if not y["partial"]]
    assert [y["year"] for y in done] == list(range(2021, 2026)) and y_partial(a)["in_average"] is False
    assert av["bank"] == 1 - math.prod(1 - y["bank"] for y in done) ** (1 / 5) and av["n"] == 5
    assert av["period"] == "2021 to 2025" and av["missing_years"] == []
    assert av["notes"] == ["2026 (Jan–Sep) is shown as observed (9 months through September 30, 2026) but is not part "
                           "of the average: a partial year is never annualized."]
    assert y_partial(a)["bank"] == 0.0921 and "Not in the Average Implied CPR (partial year)" in y_partial(a)["tooltip"]
    assert "(5 completed years)" in av["text"]


def test_missing_rates_are_not_zero_and_genuine_zeros_count(approved):
    b = [row(2019, None), row(2020, None), row(2021, 0.0), row(2022, 0.05), row(2023, 0.10), row(2024, 0.02)]
    s = [row(y, 0.08) for y in range(2019, 2025)]
    a = I.annual(sec(b, s, as_of="2024-12-31"), HZ10)
    by = {y["year"]: y for y in a["years"]}
    assert by[2019]["bank_text"] == "no rate" and "this is not a 0% rate" in by[2019]["sentences"][0]
    assert by[2021]["bank_text"] == "0.00%"                                  # genuine zero: an opening balance, no payoff
    av = a["average"]
    assert av["years"] == [2021, 2022, 2023, 2024] and av["missing_years"] == [2019, 2020] and av["n"] == 4
    assert av["bank"] == 1 - ((1 - 0.0) * (1 - 0.05) * (1 - 0.10) * (1 - 0.02)) ** (1 / 4)
    assert av["sba"] == 1 - math.prod([1 - 0.08] * 4) ** (1 / 4)              # the SBA over the same years as the bank
    assert av["notes"] == ["Not included (no rate for the bank or the SBA benchmark): 2019, 2020. The average is over "
                           "the other 4."]
    none = I.annual(sec([row(2023, None), row(2024, None)], [row(2023, .1), row(2024, .1)], as_of="2024-12-31"), HZ5)
    assert none["average"] == {"available": False, "notes": [],
                               "reason": "No completed year shown has a rate for both the bank and the SBA benchmark.",
                               # rule C-13 (16 December 2026): the selected averaging period is stated as well
                               "n_selected": 2, "window": [2023, 2024], "window_period": "2023 to 2024"}


def test_partial_year_labelled_not_annualized_and_not_compared(approved):
    y = y_partial(I.annual(sec(BANK, SBA), HZ10))
    assert y["label"] == "2026 (Jan–Sep)" and (y["bank_text"], y["sba_text"], y["diff_pp"]) == ("9.21%", "7.51%", 1.70)
    assert y["prev_year"] is None and "not annualized, so it is not compared with 2025" in y["sentences"][1]


def test_differences_and_changes_from_the_displayed_rates(approved):
    y = I.annual(sec([row(2024, 0.21984), row(2025, 0.14636)], [row(2024, 0.12104), row(2025, 0.11775)],
                     as_of="2025-12-31"), HZ10)["years"][-1]
    assert (y["bank_text"], y["sba_text"], y["diff_pp"]) == ("14.64%", "11.78%", 2.86)
    assert y["tooltip"] == ["Difference: +2.86 percentage points (bank higher)",
                            "Change from 2024: bank −7.34 pts, SBA −0.32 pts"]


def test_no_benchmark_bank_only_average(approved):
    a = I.annual(sec([row(2024, 0.1), row(2025, 0.2)], None, as_of="2025-12-31", note="Not available here."), HZ5)
    assert a["benchmark"] is False and a["average"]["sba"] is None and a["average"]["bank"] == 1 - (0.9 * 0.8) ** 0.5
    assert a["notes"][-1] == "SBA benchmark: Not available here."


def test_wording_never_claims_a_principal_balance(approved):
    a = I.annual(sec([row(2023, None), row(2024, 0.1)], [row(2023, .1), row(2024, .1)], as_of="2024-12-31"), HZ5)
    text = json.dumps(a, ensure_ascii=False).lower()
    for phrase in ("outstanding balance", "current balance of", "outstanding principal balance"):
        assert phrase not in text, phrase


def test_display_payload_rules(monkeypatch):
    """Rule C-12 (client decision 15 December 2026): the graph uses the payload's own prepayment section, the loans of
    the analysis horizon, under every horizon (it replaced the fixed full-history population of C-10)."""
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)
    full = {"criteria": {"horizon": FULL}, "prepayment": sec(BANK, SBA)}
    assert I.display_payload(full)["annual_cpr"]["years"][-1]["year"] == 2026          # Full history: own section
    own = sec([row(y, 0.05) for y in range(2021, 2026)] + [row(2026, 0.03, True, 9)],
              [row(y, 0.07) for y in range(2021, 2026)] + [row(2026, 0.04, True, 9)])
    filt = {"criteria": {"horizon": HZ5}, "prepayment": own}
    shown = I.display_payload(filt)["annual_cpr"]                                     # the horizon cohort's own rates
    assert [y["year"] for y in shown["years"]] == list(range(2021, 2027)) and all(
        y["bank"] == (0.03 if y["partial"] else 0.05) for y in shown["years"]) and "annual_cpr" not in filt
    # the C-10 full-history loader and its explicit population / reason parameters were removed (16 December 2026)
    assert set(inspect.signature(I.display_payload).parameters) == {"payload", "cpr_n"}
    assert not hasattr(AN, "annual_cpr_population") and not hasattr(AN, "_acpr_cache")
    assert not hasattr(A, "annual_cpr_live") and not hasattr(A, "annual_cpr_saved")
    for x in ({"empty": True}, {"criteria": {}}, {"prepayment": None}, {"prepayment": {"available": False}}):
        assert I.display_payload(x) is x
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", False)
    assert I.display_payload(full) is full


# ---------------------------------------------------------------- 2. real release (United Business Bank)
def page_payload(html):
    m = re.search(r'<script id="payload" type="application/json">(.*?)</script>', html, re.S)
    return json.loads(m.group(1).replace("<\\/", "</"))


def clear():
    AN._result_cache.clear(); AN._cre_cache.clear(); AN._bsp_cache.clear()      # noqa: E702


@pytest.fixture(scope="module")
def released():
    """Production configuration: approved methodology on, pending off, consolidated criteria on."""
    flags = settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY, settings.CONSOLIDATED_CRITERIA
    settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY, settings.CONSOLIDATED_CRITERIA = True, False, True
    clear()
    yield
    settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY, settings.CONSOLIDATED_CRITERIA = flags
    clear()


def dash(**extra):
    r = client.get("/dashboard", params={"period": P, **UBB, "threshold": "350,000", **extra})
    assert r.status_code == 200
    return r.text, page_payload(r.text)


def own_rates(p):
    """{year: (bank, sba)} of a page's own prepayment section (the paid-in-full rate chart)."""
    pp = p["prepayment"]
    sb = {x["year"]: x["pif_rate"] for x in (pp.get("benchmark") or {}).get("rows", [])}
    return {x["year"]: (x["pif_rate"], sb.get(x["year"])) for x in pp["lender"]["rows"]}


def assert_card_is_the_sections(p, k):
    """Rule C-12: every year of the card is the page's paid-in-full rate (same floats), and the Average Implied CPR is
    1 - [product(1 - r)]^(1/N) over its completed years with a rate for both sides."""
    own, a = own_rates(p), p["annual_cpr"]
    for y in a["years"]:
        assert (y["bank"], y["sba"]) == own[y["year"]], (k, y["year"])
    av, bench = a["average"], a["benchmark"]
    assert bench == bool(p["prepayment"].get("benchmark")), k          # no SBA section: a bank-only card, stated
    use = [y for y in a["years"] if y["in_average"] and y["bank"] is not None and (not bench or y["sba"] is not None)]
    assert av["years"] == [y["year"] for y in use] and av["n"] == len(use), k
    assert av["bank"] == 1 - math.prod(1 - y["bank"] for y in use) ** (1 / len(use)), k
    assert av["sba"] == (1 - math.prod(1 - y["sba"] for y in use) ** (1 / len(use)) if bench else None), k


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_ubb_card_uses_the_horizon_loans_of_the_paid_in_full_chart(released):
    got = {k: dash(**({"horizon": k} if k != "full" else {})) for k in ("full", "fy2000", "5y", "10y", "20y")}
    got["custom"] = dash(horizon="custom", hstart="2003-01-01", hend="2012-06-30")
    t, full = got["full"]
    assert 'id="acpr-card"' in t and t.index('id="acpr-card"') < t.index("Prepayments, liquidations and loss severity by year")
    span = {"full": (2006, 2026), "fy2000": (2006, 2026), "5y": (2021, 2026), "10y": (2016, 2026), "20y": (2006, 2026),
            "custom": (2006, 2011)}
    for k, (_, p) in got.items():
        assert (p["annual_cpr"]["first"], p["annual_cpr"]["last"]) == span[k], k
        assert_card_is_the_sections(p, k)
    # Last 5 years: the 2021-10 to 2026-09 cohort; 2021 has no opening balance (no rate, named, not 0%), 2022 is 0.00%
    by5 = {y["year"]: y for y in got["5y"][1]["annual_cpr"]["years"]}
    assert by5[2021]["bank"] is None and by5[2022]["bank_text"] == "0.00%" and round(by5[2025]["bank"] * 100, 4) == 5.9415
    av = {k: (p["annual_cpr"]["average"]["bank_text"], p["annual_cpr"]["average"]["sba_text"], p["annual_cpr"]["average"]["n"])
          for k, (_, p) in got.items()}
    assert av["5y"] == ("5.19%", "5.59%", 4) and got["5y"][1]["annual_cpr"]["average"]["missing_years"] == [2021]
    assert av["10y"] == ("13.29%", "9.21%", 9) and av["20y"] == ("11.17%", "10.07%", 19)
    assert av["full"] == ("12.93%", "11.64%", 20)
    by10 = {y["year"]: y for y in got["full"][1]["annual_cpr"]["years"]}            # Full history: the full-history rates
    assert (by10[2025]["bank_text"], by10[2025]["sba_text"]) == ("14.64%", "11.78%")
    assert (by10[2026]["bank_text"], by10[2026]["sba_text"], by10[2026]["label"]) == ("9.21%", "7.51%", "2026 (Jan–Sep)")
    by20 = {y["year"]: y for y in got["20y"][1]["annual_cpr"]["years"]}            # the owner's screen, 15 December 2026
    assert (by20[2025]["bank_text"], by20[2025]["sba_text"]) == ("14.38%", "11.78%")
    for k in ("full", "fy2000", "custom"):                    # the 2006 limit is disclosed with its reason
        assert any(I.RELIABLE_FROM_NOTE in n for n in got[k][1]["annual_cpr"]["notes"]), k


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_ubb_segment_and_na_criteria_apply_to_the_card(released):
    for k in ("full", "10y", "5y"):
        for extra in ({"seg": "below"}, {"seg": "above"}, {"na": "1"}, {"seg": "below", "na": "1", "threshold": "1,000,000"}):
            q = dict(extra, **({"horizon": k} if k != "full" else {}))
            r = client.get("/dashboard", params={"period": P, **UBB, "threshold": "350,000", **q})
            assert_card_is_the_sections(page_payload(r.text), (k, extra))
    tot = {y["year"]: y["sba"] for y in dash()[1]["annual_cpr"]["years"]}
    small = dash(seg="below")[1]["annual_cpr"]["years"]
    assert any(y["sba"] != tot[y["year"]] for y in small)                    # Small segment: another population


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_ubb_saved_analysis_reproduces_live(released, monkeypatch):
    live = dash(horizon="5y")[1]["annual_cpr"]
    s = client.post("/analyses", data={"token": A.FORM_TOKEN, "period": P, "threshold": "350000", "horizon": "5y", **UBB},
                    follow_redirects=False)
    assert s.status_code == 303, s.text[:500]
    aid = s.headers["location"].rsplit("/", 1)[1]
    rec = SV.load(aid)
    assert "annual_cpr" not in rec["payload"]
    r = client.get(f"/analyses/{aid}")
    assert r.status_code == 200 and 'id="acpr-card"' in r.text
    assert page_payload(r.text)["annual_cpr"] == live
    assert SV.load(aid) == rec
    # C-12: the card is the saved record's own frozen prepayment section; no source release is read to show it
    monkeypatch.setattr(A, "saved_source_problems", lambda *a, **k: (["source file changed"], ""))
    r = client.get(f"/analyses/{aid}")
    assert r.status_code == 200 and page_payload(r.text)["annual_cpr"] == live and SV.load(aid) == rec


@pytest.mark.skipif(not HAVE, reason="release folder absent")
@pytest.mark.parametrize("form,span", [({"horizon": "fy2000"}, (2006, 2026)), ({"horizon": "full"}, (2006, 2026)),
                                       ({"horizon": "custom", "hstart": "2015-07-01", "hend": "2026-09-30"}, (2016, 2026))])
def test_ubb_saved_analysis_keeps_its_horizon_years(released, form, span):
    q = {"hstart": form.get("hstart", ""), "hend": form.get("hend", "")}
    live = dash(**({k: v for k, v in form.items()} if form["horizon"] != "full" else {}))[1]["annual_cpr"]
    s = client.post("/analyses", data={"token": A.FORM_TOKEN, "period": P, "threshold": "350000", **UBB, **form, **q},
                    follow_redirects=False)
    assert s.status_code == 303, s.text[:500]
    aid = s.headers["location"].rsplit("/", 1)[1]
    rec = SV.load(aid)
    r = client.get(f"/analyses/{aid}")
    got = page_payload(r.text)
    assert r.status_code == 200 and got["criteria"]["horizon"]["kind"] == form["horizon"]
    assert (got["annual_cpr"]["first"], got["annual_cpr"]["last"]) == span and got["annual_cpr"] == live
    assert SV.load(aid) == rec


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_kill_switch_page_has_no_annual_cpr(monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", False)
    clear()
    try:
        for extra in ({}, {"horizon": "5y"}):
            t = client.get("/dashboard", params={"period": P, **UBB, "threshold": "350,000", **extra}).text
            assert "annual_cpr" not in page_payload(t) and 'id="acpr-card"' not in t and "annualCpr" not in t
    finally:
        clear()


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_ubb_criteria_switch_off_card_is_the_pages_own_section(monkeypatch):
    """Consolidated criteria off (earlier ApprovalDate criteria; R-5 display copy of the SBA benchmark): the card is
    still exactly the page's own prepayment section under every horizon."""
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)
    monkeypatch.setattr(settings, "ENABLE_PENDING_METHODOLOGY", False)
    monkeypatch.setattr(settings, "CONSOLIDATED_CRITERIA", False)
    clear()
    try:
        got = {k: dash(**({"horizon": k} if k != "full" else {}))[1] for k in ("full", "5y", "10y", "20y")}
        assert "basis" not in (got["full"]["criteria"]["horizon"] or {})          # the earlier criteria are in force
        assert got["full"]["prepayment"]["benchmark"]["population"].endswith("other than N/A")   # R-5 display copy
        for k, p in got.items():
            assert_card_is_the_sections(p, k)
        assert [got[k]["annual_cpr"]["first"] for k in ("5y", "10y", "20y")] == [2021, 2016, 2006]
        for k in ("5y", "10y", "20y"):       # earlier criteria: SBA prepayment benchmark under Full history only
            a = got[k]["annual_cpr"]
            assert a["benchmark"] is False and a["notes"][-1].startswith("SBA benchmark: "), k
    finally:
        clear()


# ---------------------------------------------------------------- hotfix 15 December 2026: rates above 100%
def test_rate_above_100_percent_makes_the_average_unavailable_not_a_crash(approved):
    """An annual rate above 100% (same-year originate-and-repay loans with a small opening balance) made the product of
    (1 - rate) negative; with an odd count its N-th root was complex and the dashboard failed (HTTP 500). The rate is
    kept and shown; the average is 'not available', naming the year, the side and the rate."""
    for over in ([2.62], [2.62, 1.5]):                                  # odd count (the crash) and even count
        bank = [row(y, 0.05) for y in range(2021, 2026 - len(over))] + \
               [row(2026 - len(over) + i, r) for i, r in enumerate(over)]
        a = I.annual(sec(bank, [row(y, 0.07) for y in range(2021, 2026)], as_of="2025-12-31"), HZ5)
        av = a["average"]
        assert av["available"] is False and av["reason"].startswith("Average not available: ")
        y262 = 2026 - len(over)
        assert f"{y262}: the bank 262.00%" in av["reason"] and av["notes"][0] == I.OVER_100_NOTE
        assert [y["bank_text"] for y in a["years"] if y["year"] == y262] == ["262.00%"]   # never capped or dropped
    # the SBA side too; a rate that rounds to 100.00% but exceeds it is named with four decimals
    a = I.annual(sec([row(y, 0.05) for y in range(2021, 2026)],
                     [row(y, 0.07) for y in range(2021, 2025)] + [row(2025, 1.0000049)], as_of="2025-12-31"), HZ5)
    assert a["average"]["available"] is False and "2025: the SBA benchmark 100.0005%" in a["average"]["reason"]


def test_rate_of_exactly_100_percent_is_averaged_and_explained(approved):
    a = I.annual(sec([row(y, 0.05) for y in range(2021, 2025)] + [row(2025, 1.0)],
                     [row(y, 0.07) for y in range(2021, 2026)], as_of="2025-12-31"), HZ5)
    av = a["average"]
    assert av["available"] is True and av["bank"] == 1.0 and av["bank_text"] == "100.00%"
    assert any(n.startswith("An annual rate of exactly 100% (2025: the bank)") for n in av["notes"])
    assert not any("exactly 100%" in n for n in I.annual(sec(BANK, SBA), HZ5)["average"]["notes"])   # usual case


def test_shown_never_raises_on_non_finite_values():
    assert I._shown(complex(0.1, 0.2)) is None and I._shown(float("nan")) is None and I._shown(float("inf")) is None
    assert str(I._shown(0.146367)) == "14.64" and I._shown(None) is None


@pytest.mark.skipif(not HAVE, reason="release folder absent")
@pytest.mark.parametrize("sel,q", [
    ({"name": "Security Financial Bank", "state": "WI", "cert": "14222"}, {}),
    ({"name": "Security Financial Bank", "state": "WI", "cert": "14222"}, {"na": "1"}),
    # under C-12 (the horizon's loans) a short horizon can also exceed 100%: Unity Bank 2022, 262% (Small, $500,000)
    ({"name": "Unity Bank", "state": "NJ", "cert": "33503"}, {"horizon": "5y", "seg": "below", "threshold": "500,000"}),
    ({"name": "Five Star Bank", "state": "CA", "cert": ""}, {}),
    ({"name": "FirstBank", "state": "TN", "cert": "8663"}, {"seg": "above", "na": "1"})])
def test_reported_lenders_render_with_the_average_explained(released, sel, q):
    r = client.get("/dashboard", params={"period": P, **sel, "threshold": "350,000", **q})
    assert r.status_code == 200
    av = page_payload(r.text)["annual_cpr"]["average"]
    assert av["available"] is False and "exceeds 100%" in av["reason"] and av["over_100"]


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_c12_last_20_years_of_a_reported_lender_has_no_rate_above_100_percent(released):
    """C-12: Security Financial Bank's 208.70% year (2007) belongs to its full history; its Last 20 years loans
    (disbursed from October 2006) have no opening balance in 2007, so no rate there exceeds 100% and the average is
    available (independently checked 15 December 2026: 20.01% / 10.33% over 16 years)."""
    r = client.get("/dashboard", params={"period": P, "name": "Security Financial Bank", "state": "WI", "cert": "14222",
                                         "threshold": "350,000", "na": "1", "horizon": "20y"})
    av = page_payload(r.text)["annual_cpr"]["average"]
    assert r.status_code == 200 and av["available"] is True and (av["bank_text"], av["sba_text"], av["n"]) == (
        "20.01%", "10.33%", 16)

