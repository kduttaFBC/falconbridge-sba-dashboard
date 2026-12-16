"""Step 7: saved analyses under every analysis horizon, reopening without moving the window, compatibility of saved
analyses with existing records, and Compare Lenders under a horizon. Temporary application data only (conftest.py)."""
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from webapp import analysis as AN
from webapp import app as A
from webapp import compare as CMP
from webapp import generator_bridge as GB
from webapp import saved as SV
from webapp import settings

ROOT = Path(__file__).resolve().parents[1]
P, P_OLD = "20260930", "20260630"
pytestmark = pytest.mark.skipif(not (ROOT / "source_data" / P).exists() or not (ROOT / "source_data" / P_OLD).exists(),
                                reason="release folders absent")
client = TestClient(A.app)
WI = {"name": "Citizens Bank", "state": "WI", "cert": "13055"}
ABC = {"name": "American Bank of Commerce", "state": "TX", "cert": "18609"}
GH = {"name": "Grasshopper Bank National Association", "state": "NY", "cert": "59113"}
HORIZONS = {"full": {}, "5y": {"horizon": "5y"}, "10y": {"horizon": "10y"}, "20y": {"horizon": "20y"},
            "fy2000": {"horizon": "fy2000"}, "custom": {"horizon": "custom", "hstart": "2006-10-01", "hend": "2012-09-30"}}


def token():
    return A.FORM_TOKEN


def save(lender, period=P, threshold="350000", **h):
    r = client.post("/analyses", data={"token": token(), "period": period, "threshold": threshold, **lender, **h},
                    follow_redirects=False)
    return r


def saved_id(r):
    assert r.status_code == 303, r.text[:500]
    return r.headers["location"].rsplit("/", 1)[1]


def n_records():
    d = settings.APP_DATA_DIR / "analyses"
    return len(list(d.iterdir())) if d.is_dir() else 0


def sel_of(lender, period=P):
    return GB.resolve(period, lender["name"], lender["state"], lender["cert"], None)


@pytest.mark.parametrize("hk", list(HORIZONS))
def test_save_and_reopen_under_every_horizon(hk):
    spec = HORIZONS[hk]
    aid = saved_id(save(ABC, **spec))
    a = SV.load(aid)
    h = AN.horizon(P, spec.get("horizon", "full"), spec.get("hstart"), spec.get("hend"))
    b = a["basis"]
    assert a["schema"] == SV.SCHEMA and b["horizon"]["kind"] == h["kind"] and b["horizon"]["filter"] == h["filter"]
    assert (b["horizon"]["start"], b["horizon"]["end"], b["horizon"]["as_of"]) == (h["start"], h["end"], h["as_of"])
    assert b["horizon"]["selection"]["kind"] == h["kind"]
    assert b["release"]["period"] == P and b["release"]["as_of"] == "2026-09-30" and len(b["release"]["files"]) == 4
    assert all(len(f["sha256"]) == 64 for f in b["release"]["files"])
    assert b["lender"]["cert"] == "18609" and b["threshold"] == 350000
    assert b["versions"] == AN.current_versions() and b["data_quality"]["version"].startswith("dq-1.2")
    assert b["benchmark"]["industry_list"]["count"] == b["benchmark"]["industries"] > 0
    # the saved figures are exactly the dashboard's figures for the same selection
    live = json.loads(json.dumps(AN.compute(P, sel_of(ABC), 350000, h, provisional=False), default=str))
    assert a["payload"] == live
    # the Excel job was submitted for exactly the same window (never Full history instead)
    job = A.jobs.load(a["job_id"])
    jh = job["params"]["horizon"]
    if h["filter"]:
        assert jh["kind"] == h["kind"] and jh["resolved"] == {"start": h["start"], "end": h["end"], "as_of": h["as_of"]}
    else:
        assert jh == {"kind": "full"}
    r = client.get(f"/analyses/{aid}")
    assert r.status_code == 200 and 'id="saved-basis"' in r.text and 'id="version-note"' not in r.text
    if h["filter"]:
        assert f"loans approved {h['start']} to {h['end']}" in r.text
    listing = client.get("/analyses").text
    assert aid in listing


def test_relative_horizon_keeps_its_resolved_dates(monkeypatch):
    aid = saved_id(save(WI, horizon="10y", hpin="2016-10-01..2026-09-30"))
    before = (settings.APP_DATA_DIR / "analyses" / aid / "analysis.json").read_bytes()
    real = AN.horizon

    def moved(period, kind="full", start=None, end=None):         # "Last 10 years" now resolves one year later
        h = dict(real(period, kind, start, end))
        if h["filter"] and kind == "10y":
            h["start"], h["end"] = "2017-10-01", "2027-09-30"
        return h
    monkeypatch.setattr(AN, "horizon", moved)
    r = client.get(f"/analyses/{aid}")                            # reopening: the frozen window, unchanged
    assert r.status_code == 200 and "loans approved 2016-10-01 to 2026-09-30" in r.text
    assert "2017-10-01" not in r.text.split('id="saved-basis"')[1].split("</details>")[0]
    link = re.search(r'data-live="/dashboard\?([^"]+)"', r.text).group(1)
    assert "hpin=2016-10-01..2026-09-30" in link.replace("%2E", ".")
    live = client.get("/dashboard?" + link.replace("&amp;", "&"))  # the live link refuses a moved window
    assert 'id="herr"' in live.text and "now resolves to 2017-10-01 to 2027-09-30" in live.text
    r = save(WI, horizon="10y", hpin="2016-10-01..2026-09-30")    # and so does saving the page shown before
    assert r.status_code == 400 and "now resolves" in r.text
    d = client.get(f"/analyses/{aid}/loans", params={"dim": "year", "value": "2016"}).json()
    assert "approved 2016-10-01 to 2026-09-30" in d["population"]   # drill-down uses the saved dates
    assert (settings.APP_DATA_DIR / "analyses" / aid / "analysis.json").read_bytes() == before


def test_empty_and_invalid_horizons_save_nothing():
    n, jobs_before = n_records(), len(A.jobs.list(settings.LOCAL_USER))
    r = save(WI, horizon="custom", hstart="2016-10-01", hend="2016-10-01")
    assert r.status_code == 400 and "Not saved: no eligible loan" in r.text and "Nothing was saved" in r.text
    for bad in ({"horizon": "custom", "hstart": "2020-01-01", "hend": "2019-01-01"},
                {"horizon": "custom", "hstart": "2020-01-01", "hend": "2030-01-01"},
                {"horizon": "7y"}, {"horizon": "5y", "hpin": "garbage"}):
        r = save(WI, **bad)
        assert r.status_code == 400 and "Analysis horizon not valid" in r.text, bad
    assert n_records() == n and len(A.jobs.list(settings.LOCAL_USER)) == jobs_before


def _legacy_record(lender=GH):
    """An analysis as saved before Step 7: no schema, no basis, no horizon in its criteria, no version block."""
    p = json.loads(json.dumps(AN.compute(P, sel_of(lender), 350000, provisional=False), default=str))
    p["criteria"].pop("horizon", None)
    for k in ("versions", "horizon_disclosure"):
        p.pop(k, None)
    aid = "ab" * 16
    d = settings.APP_DATA_DIR / "analyses" / aid
    d.mkdir(parents=True, exist_ok=True)
    rec = {"id": aid, "owner": settings.LOCAL_USER, "created": "2026-11-06T09:41:45", "criteria": p["criteria"],
           "view": "total", "job_id": "0" * 32, "payload": p}
    (d / "analysis.json").write_text(json.dumps(rec))
    return aid, d / "analysis.json"


def test_existing_analysis_without_horizon_metadata_keeps_full_history_and_is_not_modified():
    aid, f = _legacy_record()
    before = f.read_bytes()
    r = client.get(f"/analyses/{aid}")
    assert r.status_code == 200 and "Saved before analysis horizons" in r.text and 'id="version-note"' in r.text
    assert "saved before analysis horizons" in client.get("/analyses").text
    assert client.get(f"/analyses/{aid}/executive").status_code == 200      # Full-history views stay available
    new = saved_id(save(GH))                                                 # a Full-history analysis saved now
    r = client.get("/compare/saved", params=[("a", aid), ("a", new)])
    assert r.status_code == 200 and 'id="incompatible"' in r.text and '<table class="data score lc">' not in r.text
    assert "Not recorded for at least one analysis" in r.text
    assert f.read_bytes() == before                                          # opened, listed, compared: unchanged


def test_integrity_refuses_a_record_whose_basis_or_job_does_not_match():
    aid = saved_id(save(WI, horizon="20y", hpin="2006-10-01..2026-09-30"))
    f = settings.APP_DATA_DIR / "analyses" / aid / "analysis.json"
    a = json.loads(f.read_text())
    a["basis"]["horizon"]["start"] = "2001-10-01"
    f.write_text(json.dumps(a))
    r = client.get(f"/analyses/{aid}")
    assert r.status_code == 409 and "does not match the saved figures (horizon)" in r.text
    other = saved_id(save(WI, horizon="20y", hpin="2006-10-01..2026-09-30"))
    assert client.get("/compare/saved", params=[("a", aid), ("a", other)]).status_code == 409
    jf = A.jobs.job_dir(SV.load(other)["job_id"]) / "job.json"
    j = json.loads(jf.read_text())
    j["params"]["horizon"] = {"kind": "full"}
    jf.write_text(json.dumps(j))
    r = client.get(f"/analyses/{other}")
    assert r.status_code == 409 and "Excel workbook job" in r.text


def test_version_change_is_shown_and_figures_are_not_recalculated(monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)   # display-derived blocks need the approved switch
    aid = saved_id(save(ABC, horizon="5y", hpin="2021-10-01..2026-09-30"))
    stored = SV.load(aid)["payload"]
    cur = dict(AN.current_versions())
    monkeypatch.setattr(AN, "current_versions", lambda: {**cur, "generator": "stage1-9.9 (hypothetical)"})
    r = client.get(f"/analyses/{aid}")
    assert r.status_code == 200 and 'id="version-note"' in r.text and "generator stage1-1.8 (current stage1-9.9)" in r.text
    shown = json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', r.text, re.S).group(1)
                       .replace("<\\/", "</"))
    # the page carries the frozen figures, unchanged; plus (approved methodology) the Annual Implied CPR derived from
    # the frozen prepayment section, display only (the Static Pool loan-age and R-17 cards were removed 16 Dec 2026)
    assert "annual_cpr" in shown and "implied_cpr" not in shown and "loan_age" not in shown
    assert {k: v for k, v in shown.items() if k != "annual_cpr"} == stored
    assert "loan_age" not in stored and "implied_cpr" not in stored and "annual_cpr" not in stored
    assert SV.load(aid)["payload"] == stored


def test_saved_compare_compatible_and_each_incompatibility_explained(monkeypatch):
    a = saved_id(save(ABC, horizon="10y", hpin="2016-10-01..2026-09-30"))
    b = saved_id(save(WI, horizon="10y", hpin="2016-10-01..2026-09-30"))
    r = client.get("/compare/saved", params=[("a", a), ("a", b)])
    assert r.status_code == 200 and "Comparable: same analytical basis" in r.text and '<table class="data score lc">' in r.text
    for aid in (a, b):                                   # every column is that analysis's own frozen figures
        x = SV.load(aid)
        col = CMP.column(x["payload"], P, x["criteria"]["cert"], 350000)
        assert col["cells"]["full"]["cum_def"] in r.text and f'href="/analyses/{aid}"' in r.text
    assert "Selected period" in r.text and "loans approved 2016-10-01 to 2026-09-30" in r.text
    cases = {"Approval window": saved_id(save(WI, horizon="20y", hpin="2006-10-01..2026-09-30")),
             "Original loan balance threshold": saved_id(save(WI, threshold="1,250,000", horizon="10y",
                                                              hpin="2016-10-01..2026-09-30")),
             "SBA FOIA release": saved_id(save(WI, period=P_OLD, horizon="10y", hpin="2016-07-01..2026-06-30"))}
    cur = dict(AN.current_versions())
    with monkeypatch.context() as m:                     # an analysis saved by a different calculation version
        m.setattr(AN, "current_versions", lambda: {**cur, "financial_methodology": "fm-9.9 (hypothetical)"})
        AN._result_cache.clear()
        cases["Calculation and benchmark methodology"] = saved_id(save(WI, horizon="10y", hpin="2016-10-01..2026-09-30"))
    AN._result_cache.clear()
    for field, other in cases.items():
        before = (settings.APP_DATA_DIR / "analyses" / other / "analysis.json").read_bytes()
        r = client.get("/compare/saved", params=[("a", a), ("a", other)])
        assert r.status_code == 200 and 'id="incompatible"' in r.text, field
        assert '<table class="data score lc">' not in r.text, field         # no figures side by side
        row = r.text.split(f"<th>{field}</th>", 1)[1].split("</tr>", 1)[0]
        assert "<strong>Different</strong>" in row, field
        if field == "SBA FOIA release":
            assert "Reporting date" in r.text and r.text.count("<strong>Different</strong>") >= 3   # release, date, window
        assert (settings.APP_DATA_DIR / "analyses" / other / "analysis.json").read_bytes() == before
    assert client.get("/compare/saved", params=[("a", a)]).status_code == 400


def test_live_compare_uses_one_horizon_for_every_lender():
    h = AN.horizon(P, "custom", "2006-10-01", "2012-09-30")
    r = client.get("/compare", params=[("period", P), ("threshold", "350000"), ("horizon", "custom"),
                                       ("hstart", "2006-10-01"), ("hend", "2012-09-30"),
                                       ("l", CMP.lender_key("TX", "18609", ABC["name"])),
                                       ("l", CMP.lender_key("NY", "59113", GH["name"]))])
    assert r.status_code == 200
    col = CMP.column(AN.compute(P, sel_of(ABC), 350000, h), P, "18609", 350000)
    assert col["cells"]["full"]["cum_def"] in r.text and "Custom date range: loans approved 2006-10-01" in r.text
    assert "Grasshopper" in r.text and "no eligible loan was approved in the selected period" in r.text   # empty: no column
    bad = client.get("/compare", params=[("period", P), ("horizon", "custom"), ("hstart", "2020-01-01"),
                                         ("hend", "2019-01-01"), ("l", CMP.lender_key("TX", "18609", ABC["name"]))])
    assert 'id="herr"' in bad.text and '<table class="data score lc">' not in bad.text
    full = client.get("/compare", params=[("period", P), ("threshold", "350000"),
                                          ("l", CMP.lender_key("TX", "18609", ABC["name"]))])
    fcol = CMP.column(AN.compute(P, sel_of(ABC), 350000), P, "18609", 350000)
    assert fcol["cells"]["full"]["cum_def"] in full.text and ">Full history</button>" in full.text


def test_drilldown_under_a_horizon_reconciles_with_the_figures_on_screen():
    q = {"period": P, "threshold": "350000", **ABC, "horizon": "5y", "hpin": "2021-10-01..2026-09-30"}
    page = client.get("/dashboard", params={k: v for k, v in q.items()})
    drill = re.search(r'data-drill="/dashboard/loans\?([^"]+)"', page.text).group(1).replace("&amp;", "&")
    assert "horizon=5y" in drill and "hpin=" in drill
    pay = AN.compute(P, sel_of(ABC), 350000, AN.horizon(P, "5y"))
    years = [m["period"] for m in pay["activity"]["annual"] if m["loans"]]
    d = client.get("/dashboard/loans", params={**q, "dim": "year", "value": str(years[0])}).json()
    assert d["reconciles"] and "approved 2021-10-01 to 2026-09-30" in d["population"]
    assert d["loans"] and all("2021-10-01" <= str(x["ApprovalDate"])[:10] <= "2026-09-30" for x in d["loans"])


def test_insight_views_are_refused_for_a_horizon_analysis_with_the_reason():
    aid = saved_id(save(WI, horizon="fy2000", hpin="1999-10-01..2026-09-30"))
    for v in ("executive", "evidence", "claims"):
        r = client.get(f"/analyses/{aid}/{v}")
        assert r.status_code == 409 and "not yet available for an analysis saved with an analysis horizon" in r.text
    assert client.get(f"/analyses/{aid}").status_code == 200


def test_full_history_insight_views_open_for_a_lender_with_date_exceptions():
    """Defect found in Step 7 (present since the Step 2-3 data-quality controls): the evidence integrity check summed
    the vintage rows without the Date exceptions row, so the Executive summary, Evidence and Claims views failed for
    any lender with Date exceptions. Year rows plus Date exceptions now reconcile to the total (F5)."""
    pay = AN.compute(P, sel_of(GH), 350000)
    blk = pay["bank"]["full"]["total"]
    assert blk["date_exceptions"]["loans"] > 0                       # Grasshopper has Date exceptions
    assert sum(r["loans"] for r in blk["vintage"]) + blk["date_exceptions"]["loans"] == blk["total"]["loans"]
    aid = saved_id(save(GH))
    for v in ("executive", "evidence", "claims"):
        assert client.get(f"/analyses/{aid}/{v}").status_code == 200, v
