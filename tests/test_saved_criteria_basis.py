"""Saved analyses under the consolidated criteria (§9.12): the basis carries the analysis's own criteria (saved.basis_of
completes the horizon in memory from the frozen payload; the stored record keeps its format).

Defect fixed: the stored basis records only the horizon's kind, label and dates, so everything rebuilt from a saved
analysis (By-industry year, loan drill-down, audit downloads, Compare, wording) used the earlier ApprovalDate rules and
no segment / N/A filter, and the source check refused it (UBB Small, Last 5 years: 21 loans saved, 67 rebuilt), while
Compare treated different segment / N/A choices as compatible. Checked here, for a saved UBB Small Last-5-years
analysis: the stored record format is unchanged (the previous production release opens it the same way); basis_of
carries the criteria; each feature works and reproduces the live figures; Compare separates different N/A choices; the
analysis stays reproducible with the consolidated-criteria switch turned off; earlier-criteria records are unchanged."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from webapp import analysis as AN
from webapp import app as A
from webapp import saved as SV
from webapp import settings

ROOT = Path(__file__).resolve().parents[1]
P = "20260930"
pytestmark = pytest.mark.skipif(not (ROOT / "source_data" / P).exists(), reason="release folder absent")
UBB = {"name": "United Business Bank", "state": "CA", "cert": "57716"}
client = TestClient(A.app)
# the horizon keys the stored basis has always recorded (unchanged by this release)
STORED_HZ_KEYS = {"recorded", "kind", "label", "filter", "start", "end", "as_of", "description", "methodology"}


def clear():
    AN._result_cache.clear(); AN._cre_cache.clear(); AN._bsp_cache.clear(); AN._acpr_cache.clear()      # noqa: E702


@pytest.fixture(scope="module")
def on():
    flags = settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY, settings.CONSOLIDATED_CRITERIA
    settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY, settings.CONSOLIDATED_CRITERIA = True, False, True
    clear()
    yield
    settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY, settings.CONSOLIDATED_CRITERIA = flags
    clear()


def save(**h):
    r = client.post("/analyses", data={"token": A.FORM_TOKEN, "period": P, "threshold": "350000", **UBB, **h},
                    follow_redirects=False)
    assert r.status_code == 303, r.text[:400]
    return r.headers["location"].rsplit("/", 1)[1]


@pytest.fixture(scope="module")
def small5(on):
    return save(horizon="5y", seg="below", na="0")


def test_stored_format_unchanged_and_basis_of_carries_the_criteria(small5):
    a = SV.load(small5)
    stored = a["basis"]["horizon"]
    assert set(stored) - {"selection"} == STORED_HZ_KEYS                     # the record format of every earlier release
    assert SV.integrity(a) == []
    hz = SV.basis_of(a)["horizon"]
    ph = a["payload"]["criteria"]["horizon"]
    assert {k: hz[k] for k in SV.CRITERIA_KEYS} == {k: ph[k] for k in SV.CRITERIA_KEYS}
    assert (hz["basis"], hz["segment"], hz["include_na"]) == ("disbursement", "below", False)
    assert {k: hz[k] for k in STORED_HZ_KEYS} == {k: stored[k] for k in STORED_HZ_KEYS}
    assert SV.load(small5) == a                                              # never rewritten


def test_by_industry_year_reproduces_live(small5):
    a = SV.load(small5)
    year = a["payload"]["prepayment"]["last_complete_year"] - 1                # not the saved year: rebuilt on request
    r = client.get(f"/analyses/{small5}/prepayment/industries", params={"year": year})
    assert r.status_code == 200, r.text[:400]
    live = client.get("/dashboard/prepayment/industries", params={"period": P, **UBB, "threshold": "350,000",
                                                                  "horizon": "5y", "seg": "below", "na": "0",
                                                                  "hpin": f"{a['basis']['horizon']['start']}..{a['basis']['horizon']['end']}",
                                                                  "year": year})
    assert live.status_code == 200 and r.json()["industries"] == live.json()["industries"]


def test_loan_drilldown_and_audit_download(small5):
    a = SV.load(small5)
    r = client.get(f"/analyses/{small5}/loans", params={"dim": "year", "value": "2024"})
    assert r.status_code == 200, r.text[:400]
    j = r.json()
    n = (j.get("totals") or {}).get("loans", len(j.get("loans") or j.get("rows") or []))
    saved_loans = a["payload"]["identity"]["in_horizon"]                    # the saved Small Last-5-years population
    assert 0 < n <= saved_loans, (n, saved_loans)
    r = client.get(f"/analyses/{small5}/audit.xlsx", params={"section": "prepayment"})
    assert r.status_code == 200 and r.content[:2] == b"PK", r.text[:400]
    assert SV.load(small5) == a


def test_compare_separates_different_na_choices(on, small5):
    other_na = save(horizon="5y", seg="below", na="1")
    same = save(horizon="5y", seg="below", na="0")
    r = client.get("/compare/saved", params=[("a", small5), ("a", other_na)])
    assert "Not compared: the analyses have different" in r.text and "Comparable: same analytical basis" not in r.text
    r = client.get("/compare/saved", params=[("a", small5), ("a", same)])
    assert r.status_code == 200 and "Comparable: same analytical basis" in r.text


def test_reproducible_with_the_criteria_switch_off(small5, monkeypatch):
    a = SV.load(small5)
    year = a["payload"]["prepayment"]["last_complete_year"] - 1
    before = client.get(f"/analyses/{small5}/prepayment/industries", params={"year": year}).json()
    monkeypatch.setattr(settings, "CONSOLIDATED_CRITERIA", False)
    clear()
    r = client.get(f"/analyses/{small5}")
    assert r.status_code == 200 and SV.integrity(SV.load(small5)) == []
    after = client.get(f"/analyses/{small5}/prepayment/industries", params={"year": year})
    assert after.status_code == 200 and after.json()["industries"] == before["industries"]   # its own criteria still
    assert client.get(f"/analyses/{small5}/audit.xlsx", params={"section": "prepayment"}).status_code == 200
    assert SV.load(small5) == a


def test_earlier_criteria_records_unchanged(monkeypatch, on):
    monkeypatch.setattr(settings, "CONSOLIDATED_CRITERIA", False)
    clear()
    aid = save(horizon="5y")
    a = SV.load(aid)
    assert "basis" not in a["payload"]["criteria"]["horizon"]
    assert SV.basis_of(a) is a["basis"] and SV.integrity(a) == []           # nothing added, nothing compared differently
    clear()
