"""Average Implied CPR: the N input (rule C-13, client request 16 December 2026; webapp/implied_cpr.annual / average /
parse_n).

N = the number of most recent COMPLETED calendar years of the analysis horizon averaged by the approved geometric
Average Implied CPR (rule C-11): 1 - [product(1 - annual rate)]^(1/N). N is a whole number from N_MIN (2, governed) to
a dataset-derived maximum: the completed calendar years the horizon displays from the 2006 reliability floor (never
the partial reporting year, never a year outside the range or the release's data). Default: the maximum, which is
exactly the pre-C-13 average. Changing N changes neither the population nor any annual rate: every N's average is
computed from the same annual rows and carried in the page, so the page changes N without a request.

Covered: maximum per horizon; future reporting dates (the maximum grows with each completed year, nothing hardcoded);
independent recomputation; validation; missing rates, rates above 100% and exactly 100% inside / outside the selected
years; fewer than N_MIN completed years; the real release (dashboard, links, saving and reopening).
"""
import json
import math
import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from webapp import analysis as AN
from webapp import app as A
from webapp import implied_cpr as I
from webapp import prepayment as PP
from webapp import saved as SV
from webapp import settings

from test_annual_cpr import BANK, SBA, FULL, FY, HZ5, HZ10, HZ20, custom, row, sec

ROOT = Path(__file__).resolve().parents[1]
P = "20260930"
HAVE = (ROOT / "source_data" / P).exists()
UBB = {"name": "United Business Bank", "state": "CA", "cert": "57716"}
client = TestClient(A.app)


def geo(rates):
    """Independent geometric average."""
    return 1 - math.prod(1 - r for r in rates) ** (1 / len(rates))


def release(as_of, first=2000, rate=lambda y: 0.10 + (y - 2000) / 1000, sba=lambda y: 0.12):
    """A synthetic prepayment section for a release as of `as_of` (any date, future ones included): one row per
    calendar year from `first`, the as-of year partial unless as of 31 December."""
    d = date.fromisoformat(as_of)
    part = (d.month, d.day) != (12, 31)
    yrs = range(first, d.year + 1)
    mk = lambda f: [row(y, f(y), part and y == d.year, d.month if part and y == d.year else 12) for y in yrs]  # noqa: E731
    return sec(mk(rate), mk(sba), as_of=as_of)


# ---------------------------------------------------------------- governed / derived values
def test_governed_values_are_defined_once():
    assert I.N_MIN == 2
    assert I.FIRST_RELIABLE_YEAR == PP.PIF_DATES_RELIABLE_FROM == 2006          # imported, not restated
    src = (ROOT / "webapp" / "implied_cpr.py").read_text()
    assert "date.today" not in src and "datetime.now" not in src               # never the computer's date


@pytest.mark.parametrize("h, n_max, window", [
    (HZ5, 5, "2021 to 2025"), (HZ10, 10, "2016 to 2025"), (HZ20, 20, "2006 to 2025"),
    (FULL, 20, "2006 to 2025"), (FY, 20, "2006 to 2025"),
    (custom("2012-01-01", "2019-12-31"), 8, "2012 to 2019"),
    (custom("2012-03-01", "2019-12-31"), 7, "2013 to 2019"),                  # 2012 only partly inside the range
    (custom("2020-01-01", "2026-09-30"), 6, "2020 to 2025"),                  # the partial year is never counted
])
def test_maximum_n_per_horizon(h, n_max, window):
    a = I.annual(sec(BANK, SBA), h)
    ni = a["n_input"]
    assert ni == {"min": 2, "max": n_max, "default": n_max, "selected": n_max, "message": None, "floor": 2006}
    assert a["average"]["window_period"] == window and a["average"]["n_selected"] == n_max
    assert sorted(map(int, a["averages"])) == list(range(2, n_max + 1))


@pytest.mark.parametrize("as_of, full_max, last_done", [
    ("2026-09-30", 20, 2025), ("2026-12-31", 21, 2026), ("2027-06-30", 21, 2026), ("2030-03-31", 24, 2029),
    ("2035-12-31", 30, 2035), ("2041-09-30", 35, 2040)])
def test_future_releases_raise_the_maximum_automatically(as_of, full_max, last_done):
    """Nothing is hardcoded: each completed calendar year of a later release adds one to the Full history and FY2000
    maximum; the fixed-length presets keep their length and move with the release."""
    s = release(as_of)
    for h in (FULL, FY):
        a = I.annual(s, h)
        assert a["n_input"]["max"] == full_max and a["average"]["window"] == [2006, last_done], (as_of, h)
    for h, k in ((HZ5, 5), (HZ10, 10), (HZ20, 20)):
        a = I.annual(s, h)
        assert a["n_input"]["max"] == k and a["average"]["window"] == [last_done - k + 1, last_done], (as_of, h)
    # a custom range inside a future release: the whole calendar years inside it
    a = I.annual(s, custom("2030-01-01", "2034-12-31"))
    inside = max(0, min(2034, last_done) - 2030 + 1)
    if a is None or "unavailable" in a:
        assert inside == 0 and last_done < 2030
    elif inside >= 2:
        assert a["n_input"]["max"] == inside and a["average"]["window"] == [2030, 2030 + inside - 1]
    else:
        assert a["n_input"] is None


def test_maximum_grows_one_per_completed_year():
    maxima = [I.annual(release(f"{y}-09-30"), FULL)["n_input"]["max"] for y in range(2026, 2040)]
    assert maxima == list(range(20, 34))


def test_lender_with_a_short_history():
    """The maximum follows the data: a lender whose first year is 2015 has 11 completed years to 2025."""
    a = I.annual(release("2026-09-30", first=2015), FULL)
    assert a["n_input"]["max"] == 11 and a["average"]["window"] == [2015, 2025]
    a = I.annual(release("2026-09-30", first=2015), HZ20)
    assert a["n_input"]["max"] == 11


# ---------------------------------------------------------------- calculation
def test_each_n_is_the_geometric_average_of_the_n_most_recent_completed_years():
    s = sec(BANK, SBA)
    for h in (HZ5, HZ10, HZ20, FULL, FY, custom("2009-01-01", "2026-09-30")):
        a = I.annual(s, h)
        done = [y for y in a["years"] if not y["partial"]]
        for k in range(2, a["n_input"]["max"] + 1):
            av = a["averages"][str(k)]
            use = done[-k:]
            assert av["years"] == [y["year"] for y in use] and av["n"] == k == av["n_selected"]
            assert av["bank"] == pytest.approx(geo([y["bank"] for y in use]), rel=1e-12)
            assert av["sba"] == pytest.approx(geo([y["sba"] for y in use]), rel=1e-12)
            assert av["formula"] == "1 − [product of (1 − Annual Implied CPR)]^(1/N)"


def test_n_changes_nothing_but_the_average():
    """Same population, same annual rates, same years shown for every N; only the average differs."""
    s = sec(BANK, SBA)
    base = I.annual(s, HZ10)
    for k in ("2", "5", "9", "10"):
        a = I.annual(s, HZ10, n=k)
        assert {x: v for x, v in a.items() if x not in ("average", "n_input")} == \
            {x: v for x, v in base.items() if x not in ("average", "n_input")}
        assert a["average"] == base["averages"][k] and a["n_input"]["selected"] == int(k)


def test_default_is_the_maximum_and_equals_the_pre_c13_average():
    s = sec(BANK, SBA)
    for h in (HZ5, HZ10, HZ20, FULL, FY, custom("2012-01-01", "2019-12-31")):
        a = I.annual(s, h)
        wanted = None if h["kind"] in ("full", "fy2000") else a["n_input"]["max"]     # the horizon's own length
        pre = I.average(a["years"], True, date(2026, 9, 30), wanted)                   # the pre-C-13 call
        assert a["average"]["text"] == pre["text"] and a["average"]["bank"] == pre["bank"]
        assert a["n_input"]["selected"] == a["n_input"]["max"] == a["n_input"]["default"]


@pytest.mark.parametrize("raw", ["1", "0", "11", "-2", "2.5", "abc", "1e1", "٣", " 12 ", "99999999999999999999"])
def test_invalid_n_shows_the_default_with_a_message(raw):
    a = I.annual(sec(BANK, SBA), HZ10, n=raw)
    ni = a["n_input"]
    assert ni["selected"] == 10 and ni["message"].startswith(f"N = {raw.strip()[:12]} is not valid for this horizon")
    assert "whole number from 2 to 10" in ni["message"] and a["average"] == a["averages"]["10"]


@pytest.mark.parametrize("raw, n", [(None, 10), ("", 10), ("  ", 10), ("2", 2), (" 7 ", 7), ("10", 10), ("007", 7)])
def test_valid_n(raw, n):
    ni = I.annual(sec(BANK, SBA), HZ10, n=raw)["n_input"]
    assert ni["selected"] == n and ni["message"] is None


# ---------------------------------------------------------------- safeguards inside the selected years
def test_missing_rate_inside_the_selected_years_is_named():
    bank = [row(y, None if y == 2023 else 0.1) for y in range(2006, 2026)] + [row(2026, 0.05, True, 9)]
    sba = [row(y, 0.12) for y in range(2006, 2026)] + [row(2026, 0.05, True, 9)]
    a = I.annual(sec(bank, sba), HZ10, n="4")
    av = a["average"]
    assert av["window_period"] == "2022 to 2025" and av["n_selected"] == 4 and av["n"] == 3
    assert av["missing_years"] == [2023] and av["years"] == [2022, 2024, 2025]
    assert any("Not included (no rate for the bank or the SBA benchmark): 2023" in t for t in av["notes"])
    assert a["averages"]["2"]["missing_years"] == [] and a["averages"]["2"]["n"] == 2   # 2024-2025: none missing


def test_rate_above_100_applies_only_inside_the_selected_years():
    bank = [row(y, 2.62 if y == 2018 else 0.1) for y in range(2006, 2026)] + [row(2026, 0.05, True, 9)]
    sba = [row(y, 0.12) for y in range(2006, 2026)] + [row(2026, 0.05, True, 9)]
    a = I.annual(sec(bank, sba), HZ10)
    for k in range(8, 11):                                       # 2018-2025 .. 2016-2025 include 2018
        av = a["averages"][str(k)]
        assert av["available"] is False and av["over_100"] == [{"year": 2018, "side": "bank", "rate": 2.62}]
        assert av["reason"].startswith("Average not available") and av["n_selected"] == k
    for k in range(2, 8):                                        # 2019-2025 and shorter: 2018 not selected
        assert a["averages"][str(k)]["available"] is True
    assert [y["bank"] for y in a["years"] if y["year"] == 2018] == [2.62]   # the annual rate is shown, never capped


def test_exactly_100_inside_the_selected_years():
    bank = [row(y, 1.0 if y == 2025 else 0.1) for y in range(2006, 2026)] + [row(2026, 0.05, True, 9)]
    sba = [row(y, 0.12) for y in range(2006, 2026)] + [row(2026, 0.05, True, 9)]
    av = I.annual(sec(bank, sba), HZ5, n="3")["average"]
    assert av["available"] and av["bank"] == 1.0 and any("exactly 100%" in t for t in av["notes"])


def test_partial_year_never_averaged_for_any_n():
    a = I.annual(sec(BANK, SBA), FULL)
    for av in a["averages"].values():
        assert 2026 not in av["years"] and any("not part of the average" in t for t in av["notes"])


def test_fewer_than_two_completed_years_keep_the_previous_card():
    """Not decided by the client (see the release report): no N to choose; the pre-C-13 average is shown."""
    a = I.annual(sec(BANK, SBA), custom("2025-01-01", "2026-09-30"))
    assert a["n_input"] is None and a["averages"] is None and a["average"]["n"] == 1
    a = I.annual(sec(BANK, SBA), custom("2025-03-01", "2026-09-30"))      # no completed year inside
    assert a["n_input"] is None and a["average"]["available"] is False


# ---------------------------------------------------------------- real release: pages, links, saved analyses
def page_payload(html):
    m = re.search(r'<script id="payload" type="application/json">(.*?)</script>', html, re.S)
    return json.loads(m.group(1).replace("<\\/", "</"))


@pytest.fixture
def approved(monkeypatch):
    """Production configuration (approved on, pending off, consolidated criteria on; tests/conftest.py defaults the
    consolidated switch off), caches cleared around it."""
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)
    monkeypatch.setattr(settings, "ENABLE_PENDING_METHODOLOGY", False)
    monkeypatch.setattr(settings, "CONSOLIDATED_CRITERIA", True)
    clear()
    yield
    clear()


def clear():
    AN._result_cache.clear(); AN._cre_cache.clear(); AN._bsp_cache.clear()      # noqa: E702


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_dashboard_link_and_page_carry_every_n(approved, monkeypatch):
    q = {"period": P, **UBB, "threshold": "350,000", "horizon": "10y"}
    calls = []
    real = AN.compute
    monkeypatch.setattr(AN, "compute", lambda *a, **k: calls.append(1) or real(*a, **k))
    r = client.get("/dashboard", params=q)
    a = page_payload(r.text)["annual_cpr"]
    assert r.status_code == 200 and 'id="acpr-n-in"' in r.text and a["n_input"]["max"] == 9 + 1
    assert set(a["averages"]) == {str(k) for k in range(2, 11)}             # every N in the page: no request needed
    assert a["averages"]["10"]["bank_text"] == "13.29%" and a["averages"]["10"]["sba_text"] == "9.21%"  # production
    r4 = client.get("/dashboard", params={**q, "cpr_n": "4"})
    a4 = page_payload(r4.text)["annual_cpr"]
    assert a4["n_input"]["selected"] == 4 and a4["average"] == a["averages"]["4"]
    assert {k: v for k, v in a4.items() if k not in ("average", "n_input")} == \
        {k: v for k, v in a.items() if k not in ("average", "n_input")}
    assert '<input type="hidden" name="cpr_n" value="4">' in r4.text            # Save / criteria forms carry N
    bad = client.get("/dashboard", params={**q, "cpr_n": "11"})
    ab = page_payload(bad.text)["annual_cpr"]
    assert bad.status_code == 200 and ab["n_input"]["selected"] == 10 and "N = 11 is not valid" in ab["n_input"]["message"]
    assert len(calls) == 3                                    # one (cached) calculation per page, none for N itself


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_saved_analysis_keeps_n(approved, monkeypatch):
    monkeypatch.setattr(A, "submit_job", lambda *a, **k: {"id": "c" * 32})
    form = {"token": A.FORM_TOKEN, "period": P, "threshold": "350000", **UBB, "horizon": "10y", "cpr_n": "4"}
    live = page_payload(client.get("/dashboard", params={**{k: v for k, v in form.items() if k != "token"}}).text)
    hp = live["criteria"]["horizon"]
    form["hpin"] = f"{hp['start']}..{hp['end']}"
    s = client.post("/analyses", data=form, follow_redirects=False)
    assert s.status_code == 303, s.text[:300]
    aid = s.headers["location"].rsplit("/", 1)[1]
    rec = SV.load(aid)
    assert rec["cpr_n"] == 4 and "annual_cpr" not in rec["payload"]             # N beside the frozen figures
    assert SV.integrity(rec, None) == []
    page = page_payload(client.get(f"/analyses/{aid}").text)["annual_cpr"]
    assert page["n_input"]["selected"] == 4 and page["average"] == live["annual_cpr"]["averages"]["4"]
    other = page_payload(client.get(f"/analyses/{aid}", params={"cpr_n": "7"}).text)["annual_cpr"]
    assert other["n_input"]["selected"] == 7 and SV.load(aid) == rec              # viewing another N saves nothing
    # without an explicit N: the default (maximum) is recorded
    form2 = dict(form, cpr_n="")
    s2 = client.post("/analyses", data=form2, follow_redirects=False)
    assert SV.load(s2.headers["location"].rsplit("/", 1)[1])["cpr_n"] == 10
    # an invalid N saves nothing
    s3 = client.post("/analyses", data=dict(form, cpr_n="1"), follow_redirects=False)
    assert s3.status_code == 400 and "Not saved: N = 1 is not valid" in s3.text


@pytest.mark.skipif(not HAVE, reason="release folder absent")
def test_saved_analysis_without_n_opens_at_the_default(approved, monkeypatch):
    """Analyses saved before C-13 have no N: they open at the maximum, the average they showed before."""
    monkeypatch.setattr(A, "submit_job", lambda *a, **k: {"id": "d" * 32})
    s = client.post("/analyses", data={"token": A.FORM_TOKEN, "period": P, "threshold": "350000", **UBB},
                    follow_redirects=False)
    aid = s.headers["location"].rsplit("/", 1)[1]
    rec = SV.load(aid)
    rec.pop("cpr_n")
    (SV.DIR / aid / "analysis.json").write_text(json.dumps(rec, default=str), encoding="utf-8")
    a = page_payload(client.get(f"/analyses/{aid}").text)["annual_cpr"]
    assert a["n_input"]["selected"] == a["n_input"]["max"] and a["average"]["bank_text"] == "12.93%"


def test_kill_switch_has_no_n(monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", False)
    p = {"criteria": {"horizon": HZ10}, "prepayment": sec(BANK, SBA)}
    assert I.display_payload(p, "4") is p
