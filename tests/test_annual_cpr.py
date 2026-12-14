"""Annual Implied CPR chart (client approval 14 December 2026; webapp/implied_cpr.annual): presentation only.

The rate is the payload's existing annual paid-in-full rate (prepayment.rates: original amount paid in full in the
calendar year / estimated opening balance), bank and industry-matched SBA benchmark, latest 10 calendar years, the
partial year labelled and not annualized. Checked here: the values are the payload's own (identity, no recalculation);
window; partial-year labelling and no prior-year comparison for it; differences and changes computed from the displayed
rates; every sentence case; the kill switch; live and saved pages; payload and saved record unchanged. The rates
themselves were validated with the prepayment engine (tests/test_prepayment.py, acceptance/prepayment) and are not
re-derived here; the UBB spot values below are the independent recomputation of 14 December 2026."""
import json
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


def row(y, rate, partial=False, months=12, caveat=False):
    return {"year": y, "pif_rate": rate, "partial": partial, "months": months, "pif_dates_caveat": caveat}


def pp(bank, sba=None, as_of="2026-09-30", note=None):
    return {"prepayment": {"available": True, "as_of": as_of, "lender": {"rows": bank},
                           "benchmark": {"rows": sba} if sba is not None else None, "benchmark_note": note}}


@pytest.fixture
def approved(monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)


BANK = [row(y, 0.10 + (y - 2010) / 1000) for y in range(2010, 2026)] + [row(2026, 0.0921, True, 9)]
SBA = [row(y, 0.12) for y in range(2010, 2026)] + [row(2026, 0.0751, True, 9)]


def test_values_are_the_payloads_own_rates_latest_ten_years(approved):
    payload = pp(BANK, SBA)
    before = json.dumps(payload)
    shown = I.display_payload(payload)
    assert json.dumps(payload) == before and "annual_cpr" not in payload            # display copy only
    assert shown["prepayment"] is payload["prepayment"]
    a = shown["annual_cpr"]
    assert [y["year"] for y in a["years"]] == list(range(2017, 2027)) and (a["first"], a["last"]) == (2017, 2026)
    by = {r["year"]: r for r in BANK}
    for y in a["years"]:                                         # identity: the same floats, nothing recalculated
        assert y["bank"] is by[y["year"]]["pif_rate"] and y["sba"] == {r["year"]: r for r in SBA}[y["year"]]["pif_rate"]
    assert a["default_year"] == 2025 and a["benchmark"] is True
    assert any("numerically equivalent to the paid-in-full rate" in n for n in a["notes"])
    assert any("estimated CPR proxy based on original loan amounts" in n for n in a["notes"])
    assert any("at or after maturity" in n and "same year" in n for n in a["notes"])


def test_fewer_years_when_the_bank_starts_later(approved):
    a = I.annual(pp([row(2023, None), row(2024, 0.05), row(2025, 0.07)], as_of="2025-12-31"))
    assert [y["year"] for y in a["years"]] == [2023, 2024, 2025] and a["benchmark"] is False
    first = a["years"][0]
    assert first["bank_text"] == "no rate" and "no estimated outstanding balance" in first["sentences"][0]
    assert a["years"][1]["sentences"][1] == "No comparison with 2023: the bank has no figure for that year."
    assert "No SBA benchmark figure is available" in a["years"][2]["sentences"][0]
    assert not any(y["partial"] for y in a["years"])


def test_partial_year_labelled_not_annualized_and_not_compared(approved):
    y = I.annual(pp(BANK, SBA))["years"][-1]
    assert y["label"] == "2026 (Jan–Sep)" and y["partial"] and y["months"] == 9
    assert (y["bank_text"], y["sba_text"], y["diff_pp"]) == ("9.21%", "7.51%", 1.70)
    assert y["prev_year"] is None and y["bank_change_pp"] is None and y["sba_change_pp"] is None
    assert y["sentences"][0] == ("In January to September 2026, the bank's Annual Implied CPR was 9.21%, compared with "
                                 "7.51% for the industry-matched SBA benchmark: 1.70 percentage points higher.")
    assert "not annualized, so it is not compared with 2025" in y["sentences"][1]
    assert "same 9 months" in y["sentences"][1]
    assert y["tooltip"][1] == "Change from 2025: not compared (partial year, 9 months, not annualized)"
    notes = I.annual(pp(BANK, SBA))["notes"]
    assert any(n.startswith("2026 (Jan–Sep): a partial reporting year (9 months, through September 30, 2026)")
               for n in notes)


def test_differences_and_changes_from_the_displayed_rates(approved):
    # 0.14636 -> 14.64% and 0.11775 -> 11.78% (half-up): difference 2.86 = 14.64 - 11.78, not round(2.861, 2)
    b = [row(2024, 0.21984), row(2025, 0.14636)]
    s = [row(2024, 0.12104), row(2025, 0.11775)]
    y = I.annual(pp(b, s, as_of="2025-12-31"))["years"][-1]
    assert (y["bank_text"], y["sba_text"], y["diff_pp"]) == ("14.64%", "11.78%", 2.86)
    assert (y["bank_change_pp"], y["sba_change_pp"], y["prev_year"]) == (-7.34, -0.32, 2024)
    assert y["sentences"][1] == ("Compared with 2024, the bank's rate fell by 7.34 percentage points (from 21.98% in "
                                 "2024) and the SBA benchmark's fell by 0.32 percentage points (from 12.10% in 2024).")
    assert y["tooltip"] == ["Difference: +2.86 percentage points (bank higher)",
                            "Change from 2024: bank −7.34 pts, SBA −0.32 pts"]


def test_lower_equal_unchanged_and_one_point(approved):
    b = [row(2024, 0.05), row(2025, 0.05)]
    s = [row(2024, 0.04), row(2025, 0.06)]
    y = I.annual(pp(b, s, as_of="2025-12-31"))["years"][-1]
    assert y["sentences"][0].endswith("for the industry-matched SBA benchmark: 1.00 percentage point lower.")
    assert y["sentences"][1] == ("Compared with 2024, the bank's rate was unchanged at 5.00% and the SBA benchmark's "
                                 "rose by 2.00 percentage points (from 4.00% in 2024).")
    assert y["tooltip"] == ["Difference: −1.00 percentage points (bank lower)", "Change from 2024: bank no change, SBA +2.00 pts"]
    same = I.annual(pp([row(2025, 0.07)], [row(2025, 0.07)], as_of="2025-12-31"))["years"][0]
    assert same["sentences"][0].endswith("was 7.00%, the same as the industry-matched SBA benchmark.")
    assert same["tooltip"][0] == "Difference: none (the same rate)"


def test_no_benchmark_note_and_caveat(approved):
    a = I.annual(pp([row(2004, 0.1, caveat=True), row(2005, 0.2, caveat=True)], None, as_of="2005-12-31",
                    note="The industry-matched SBA benchmark is shown for Full history only."))
    assert a["notes"][-1] == "SBA benchmark: The industry-matched SBA benchmark is shown for Full history only."
    assert a["years"][-1]["sentences"][-1].startswith("Payoff dates before 2006 are incomplete")
    assert a["years"][-1]["tooltip"] == ["Change from 2004: bank +10.00 pts"]


def test_absent_without_a_prepayment_section_and_under_the_kill_switch(monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)
    for x in ({"empty": True}, {"criteria": {}}, {"prepayment": None}, {"prepayment": {"available": False}},
              {"prepayment": {"cumulative": [1]}}):
        assert I.annual(x) is None and I.display_payload(x) is x
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", False)
    p = pp(BANK, SBA)
    assert I.display_payload(p) is p


# ---------------------------------------------------------------- real release (United Business Bank)
def page_payload(html):
    m = re.search(r'<script id="payload" type="application/json">(.*?)</script>', html, re.S)
    return json.loads(m.group(1).replace("<\\/", "</"))


@pytest.fixture(scope="module")
def released():
    """Production configuration: approved methodology on, pending off, consolidated criteria on (the release this chart
    joins; conftest turns them off for the earlier-criteria suite)."""
    flags = settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY, settings.CONSOLIDATED_CRITERIA
    settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY, settings.CONSOLIDATED_CRITERIA = True, False, True
    AN._result_cache.clear(); AN._cre_cache.clear(); AN._bsp_cache.clear()      # noqa: E702
    yield
    settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY, settings.CONSOLIDATED_CRITERIA = flags
    AN._result_cache.clear(); AN._cre_cache.clear(); AN._bsp_cache.clear()      # noqa: E702


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_ubb_live_and_saved_pages(released):
    r = client.get("/dashboard", params={"period": P, **UBB, "threshold": "350,000"})
    assert r.status_code == 200
    t = r.text
    assert 'id="acpr-card"' in t and t.index('id="acpr-card"') < t.index("Prepayments, liquidations and loss severity by year")
    assert 'id="c-pp-pif"' in t and 'id="c-pp-liq"' in t                    # the existing charts stay
    pay = page_payload(t)
    a, rows = pay["annual_cpr"], pay["prepayment"]
    assert [y["year"] for y in a["years"]] == list(range(2017, 2027))
    lb = {x["year"]: x["pif_rate"] for x in rows["lender"]["rows"]}
    sb = {x["year"]: x["pif_rate"] for x in rows["benchmark"]["rows"]}
    assert all(y["bank"] == lb[y["year"]] and y["sba"] == sb[y["year"]] for y in a["years"])
    by = {y["year"]: y for y in a["years"]}
    # independent recomputation from the FOIA files, 14 December 2026 (default criteria: Full history, Total, N/A
    # excluded; industry-matched SBA): 2025 bank 14.64%, SBA 11.78%; 2026 (Jan-Sep) bank 9.21%, SBA 7.51%
    assert (by[2025]["bank_text"], by[2025]["sba_text"]) == ("14.64%", "11.78%")
    assert (by[2026]["bank_text"], by[2026]["sba_text"], by[2026]["label"]) == ("9.21%", "7.51%", "2026 (Jan–Sep)")
    # saved analysis: nothing new stored; the page derives the same block from the frozen prepayment rows
    s = client.post("/analyses", data={"token": A.FORM_TOKEN, "period": P, "threshold": "350000", **UBB},
                    follow_redirects=False)
    assert s.status_code == 303, s.text[:500]
    aid = s.headers["location"].rsplit("/", 1)[1]
    rec = SV.load(aid)
    assert "annual_cpr" not in rec["payload"]
    r = client.get(f"/analyses/{aid}")
    assert r.status_code == 200 and 'id="acpr-card"' in r.text
    assert page_payload(r.text)["annual_cpr"] == a
    assert SV.load(aid) == rec


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_kill_switch_page_has_no_annual_cpr(monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", False)
    AN._result_cache.clear(); AN._cre_cache.clear(); AN._bsp_cache.clear()      # noqa: E702
    try:
        t = client.get("/dashboard", params={"period": P, **UBB, "threshold": "350,000"}).text
        assert "annual_cpr" not in page_payload(t) and 'id="acpr-card"' not in t and "annualCpr" not in t
    finally:
        AN._result_cache.clear(); AN._cre_cache.clear(); AN._bsp_cache.clear()      # noqa: E702
