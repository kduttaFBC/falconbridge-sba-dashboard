"""8 December 2026 release: approved methodology (FalconBridge decisions 1-6), kill switch, settings lock, Q-4 hidden,
the N/A-NAICS inventory, the year-selector endpoint, saved-analysis pages and validator findings 3 and 4.

Real releases (skipped when absent); temporary application data only (conftest.py)."""
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from webapp import analysis as AN
from webapp import app as A
from webapp import benchmark_analysis as BA
from webapp import compare as CMP
from webapp import generator_bridge as GB
from webapp import methodology as M
from webapp import naics_exclusion as NX
from webapp import prepayment as PP
from webapp import saved as SV
from webapp import settings

ROOT = Path(__file__).resolve().parents[1]
P6, P9 = "20260630", "20260930"
UBB = ("United Business Bank", "CA", "57716")
US_METRO = ("US Metro Bank", "CA", "58310")
FINWISE = ("FinWise Bank", "UT", "35323")
needs_release = pytest.mark.skipif(not ((ROOT / "source_data" / P6).exists() and (ROOT / "source_data" / P9).exists()),
                                   reason="release folders absent")
client = TestClient(A.app)
Q9 = dict(period=P9, name=UBB[0], state=UBB[1], cert=UBB[2], threshold="350,000")


@pytest.fixture
def switches(monkeypatch):
    def set_(approved=True, pending=False):
        monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", approved)
        monkeypatch.setattr(settings, "ENABLE_PENDING_METHODOLOGY", pending)
    set_()
    return set_


def _j(x):
    return json.loads(json.dumps(x, default=str))


def page_payload(text):
    m = re.search(r'<script id="payload" type="application/json">(.*?)</script>', text, re.S)
    return json.loads(m.group(1).replace("<\\/", "</"))


# ------------------------------------------------------------------ switches and settings lock
def test_switch_helpers(switches):
    assert M.approved() and not M.pending()
    switches(True, True)
    assert M.pending()
    switches(False, True)                     # the kill switch overrides the pending switch
    assert not M.approved() and not M.pending()


def test_settings_locked_unless_pending(switches, monkeypatch):
    env = {"FBX_LOAN_AGE_SETTINGS": '{"min_vintages": 3}', "FBX_NAICS_SETTINGS": '{"share_denominator": "total"}',
           "FBX_BENCHMARK_TRIANGLE_SETTINGS": '{"population": "all_sba"}'}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    from webapp import loan_age as LA
    assert LA.effective_settings() == LA.SETTINGS
    assert NX.effective_settings() == NX.APPROVED_SETTINGS
    assert BA.effective_settings() == BA.validate({}) and BA.is_approved(BA.effective_settings())
    assert M.env_override("FBX_LOAN_AGE_SETTINGS") == ""
    line = M.startup_line()
    assert "IGNORED" in line and "FBX_LOAN_AGE_SETTINGS" in line and "FBX_CRE_TERM_MONTHS" not in line
    switches(True, True)
    assert LA.effective_settings()["min_vintages"] == 3 and NX.effective_settings()["share_denominator"] == "total"
    assert BA.effective_settings()["loan_age"]["min_vintages"] == 3          # bank and SBA: one source
    assert "exploratory overrides in effect" in M.startup_line()


def test_approved_values_are_code_constants():
    from webapp import loan_age as LA
    assert LA.SETTINGS == {"method": "weighted_observed", "include_partial": False, "min_loans": 10,
                           "first_vintage": None, "last_vintage": None, "max_age": None, "min_vintages": 5}
    assert NX.APPROVED_SETTINGS == {"exclude": ["N/A", "missing"], "scope": list(NX.SCOPE_CHOICES),
                                    "share_denominator": "classified", "benchmark_industry_match": "exclude_na"}
    assert BA.APPROVED == {"population": "industry_matched"} and settings.CRE_TERM_APPROVED == 120


# ------------------------------------------------------------------ kill switch
@needs_release
def test_kill_switch_removes_every_new_section(switches):
    switches(False)
    sel = GB.resolve(P9, *UBB)
    p = AN.compute(P9, sel, 350000)
    assert p is AN.compute(P9, sel, 350000, provisional=False)
    assert not {BA.PAYLOAD_KEY, "provisional_cre", "loan_age", NX.PAYLOAD_KEY} & set(p)
    assert NX.display_payload(P9, sel, p, AN.horizon(P9)) is p and A.with_loan_age(p) is p
    t = client.get("/dashboard", params=dict(Q9, tab="benchmark")).text
    for s in ('id="bsp-card"', 'id="la-card"', 'id="cre-split"', "nx-note", "nx-bench-pop", "Methodology confirmed"):
        assert s not in t, s
    r = client.get("/dashboard/prepayment/industries", params=dict(Q9, year=2012)).json()
    assert "N/A" in [x["name"] for x in r["industries"]] and "naics_exclusion" not in r


# ------------------------------------------------------------------ Q-4 stays hidden
@needs_release
def test_q4_hidden_unless_pending(switches):
    t = client.get("/dashboard", params=dict(Q9, tab="benchmark")).text
    pay = page_payload(t)
    assert pay[BA.PAYLOAD_KEY]["approved"] and "by_vintage" not in pay[BA.PAYLOAD_KEY]
    assert 'id="bsp-liq"' not in t and "Liquidation and charge-off analysis by vintage" not in t
    assert "pending client confirmation" not in t
    switches(True, True)
    t = client.get("/dashboard", params=dict(Q9, tab="benchmark")).text
    assert 'id="bsp-liq"' in t and "Provisional — pending client confirmation" in t


# ------------------------------------------------------------------ N/A-NAICS inventory (owner requirement 1)
def _names(rows):
    return {r["name"] for r in rows}


@needs_release
def test_naics_inventory(switches):
    statuses = [x[1] for x in NX.INVENTORY]
    assert set(statuses) == {"excludes", "includes"} and statuses.count("excludes") == 8
    sel = GB.resolve(P9, *UBB)
    h = AN.horizon(P9)
    live = AN.compute(P9, sel, 350000, h)
    d = NX.display_payload(P9, sel, live, h)
    confirmed = AN.compute(P9, sel, 350000, h, provisional=False)
    bank_ind = [r["name"] for r in confirmed["bank"]["full"]["total"]["industry"]]
    assert "N/A" in bank_ind                                            # UBB has 76 N/A loans
    na_free = sorted(n for n in bank_ind if n != "N/A")
    V = d[NX.PAYLOAD_KEY]["views"]
    # --- excludes N/A: every live industry view and industry-matched SBA comparison the decision covers
    used = {
        "industries_tab": _names(V["industries_tab"]["rows"]),
        "lending_activity": _names(d["activity"]["industry_year"]["industries"]) | {
            t["name"] for c in d["activity"]["concentration_by_year"] for t in c["top"]},
        "insights": {ln["text"] for g in d["insights"]["groups"].values() for ln in g["lines"] if ln["kind"] == "industry"},
        "prepayment_industry": _names(d["prepayment"]["industries"]),
        "benchmark_industry_comparison": set().union(*(_names(r) for r in d["industry_comparison"].values())),
        "sba_static_pool": set(d[BA.PAYLOAD_KEY]["population"]["industry_list"]),
    }
    for k, names in used.items():
        assert "N/A" not in names and not any("Not classified" in n for n in names), k
    assert d[BA.PAYLOAD_KEY]["population"]["industry_list"] == na_free and d[BA.PAYLOAD_KEY]["population"]["na_excluded"]
    release = PP.release_grid(GB.periods()[P9], progress=lambda *_: None)
    na_free_pp = [k for k in na_free if k in release["industries"]]
    assert d["prepayment"]["benchmark"]["loans"] == PP.add(release["industries"], na_free_pp)["loans"]
    assert d["prepayment"]["benchmark"]["loans"] == live["prepayment"]["benchmark"]["loans"] - release["industries"]["N/A"]["loans"]
    assert all(c["bench_cum_pif"] is None or c["vintage"] for c in d["prepayment"]["cumulative"])
    assert d["prepayment"]["cumulative"] != live["prepayment"]["cumulative"]            # SBA column re-based
    # year-selector endpoint: any year without N/A; the page's year equals the page's own table
    last = d["prepayment"]["last_complete_year"]
    r = client.get("/dashboard/prepayment/industries", params=dict(Q9, year=last)).json()
    assert r["industries"] == _j(d["prepayment"]["industries"])
    for y in (2012, 2020, last):
        r = client.get("/dashboard/prepayment/industries", params=dict(Q9, year=y)).json()
        assert "N/A" not in _names(r["industries"]) and r["naics_exclusion"]["excluded_industries"] in ([], ["N/A"])
    # --- includes N/A (deliberately; listed as open points and stated on the page)
    assert "N/A" in _names(live["benchmark"]["total"]["sector"])
    assert live["benchmark_population"]["industries"] == len(bank_ind)
    assert "N/A" in _names(live["bank"]["full"]["cre"]["industry"])
    assert "N/A" in _names(confirmed["industry_comparison"]["total"])                   # audit / saved basis
    assert "N/A" in _names(confirmed["bank"]["full"]["total"]["industry"])
    t = client.get("/dashboard", params=dict(Q9, tab="benchmark")).text
    for idd in ("nx-bench-pop", "nx-bench-pop-b", "nx-bench-pop-v", "nx-bind", "nx-ind", "nx-act", "nx-pp", "nx-pp-bench"):
        assert f'id="{idd}"' in t, idd
    assert M.BENCHMARK_NA_NOTE in t.replace("&#39;", "'")
    c = client.get("/compare", params=[("period", P9), ("threshold", "350000"), ("tab", "benchmark"),
                                       ("l", "CA|57716|United Business Bank")]).text
    assert 'id="nx-bench-pop"' in c


# ------------------------------------------------------------------ saved analyses
@needs_release
def test_saved_record_unchanged_and_page_shows_derivable_sections(switches, monkeypatch):
    monkeypatch.setattr(A, "submit_job", lambda *a, **k: {"id": "e" * 32})
    r = client.post("/analyses", data=dict(Q9, token=A.FORM_TOKEN, view="both"), follow_redirects=False)
    assert r.status_code == 303
    a = SV.load(r.headers["location"].rsplit("/", 1)[1])
    confirmed = AN.compute(P9, GB.resolve(P9, *UBB), 350000, AN.horizon(P9), provisional=False)
    assert _j(a["payload"]) == _j(confirmed)                                    # no new keys in saved records
    assert not {BA.PAYLOAD_KEY, "provisional_cre", "loan_age", NX.PAYLOAD_KEY} & set(a["payload"])
    t = client.get(r.headers["location"]).text
    # Static Pool simplification (16 December 2026): the pooled loan-age card is no longer derived on the dashboard;
    # the approved display-derived block a saved analysis still shows is the Annual Implied CPR (frozen prepayment)
    assert 'id="la-card"' not in t and "loan_age" not in page_payload(t)
    assert 'id="saved-methodology"' in t and 'id="bsp-card"' not in t and "nx-note" not in t
    assert page_payload(t)["annual_cpr"]["years"] and 'id="acpr-card"' in t
    assert SV.load(a["id"]) == a                                                # opening does not change the record
    switches(False)
    t = client.get(r.headers["location"]).text
    assert 'id="la-card"' not in t and 'id="saved-methodology"' not in t and 'id="acpr-card"' not in t


def test_save_refuses_live_payloads():
    """Finding 3: saved.save itself refuses the live CRE split (and the N/A display copy)."""
    for key in ("provisional_cre", "provisional_naics"):
        with pytest.raises(ValueError, match=key):
            SV.save("u", {"criteria": {}, key: {}}, "0" * 32, "both")


# ------------------------------------------------------------------ Compare Lenders: every column (finding 4)
def _req():
    return Request({"type": "http", "method": "GET", "path": "/compare", "headers": [], "query_string": b"",
                    "server": ("testserver", 80), "scheme": "http", "root_path": "", "app": A.app})


@needs_release
def test_compare_cre_requires_every_column(switches):
    h = AN.horizon(P6)
    p1 = AN.compute(P6, GB.resolve(P6, *US_METRO), 350000, h)
    p2 = AN.compute(P6, GB.resolve(P6, *FINWISE), 350000, h, provisional=False)       # no CRE split
    cols = []
    for p, cert in ((p1, US_METRO[2]), (p2, FINWISE[2])):
        c = CMP.column(p, P6, cert, 350000, [])
        c.update(color=CMP.COLORS[len(cols)], _partial_year=p.get("partial_year"), _recent_from=None)
        cols.append(c)

    def html(columns):
        return A._compare_page(_req(), period=P6, periods=[P6], t=350000, terr=None, columns=columns, problems=[],
                               too_many=False, keys=[], tab="benchmark", h=h, mode="live").body.decode()
    mixed = html(cols)
    assert "provisional_cre" in cols[0] and "provisional_cre" not in cols[1]
    assert 'id="cre-provisional"' not in mixed and 'data-cat="cre"' not in mixed
    assert "FalconBridge's method does not split" in mixed
    both = html(cols[:1])
    assert 'id="cre-provisional"' in both and 'data-cat="cre"' in both


# ------------------------------------------------------------------ caches: no copy of the confirmed payload
@needs_release
def test_cre_cache_holds_deltas_and_base_is_untouched(switches):
    sel = GB.resolve(P6, *US_METRO)
    h = AN.horizon(P6)
    base = AN.compute(P6, sel, 350000, h, provisional=False)
    before = json.dumps(base, default=str)
    live = AN.compute(P6, sel, 350000, h)
    assert json.dumps(base, default=str) == before
    assert live["benchmark"]["total"] is base["benchmark"]["total"] and live["static_pool"] is base["static_pool"]
    for d in AN._cre_cache.values():
        assert "criteria" not in d and set(d) == {"bank", *AN.CRE_KEYS, "default_line", "provisional_cre", "insights"}
    assert len(AN._cre_cache) <= AN.CRE_CACHE and len(AN._bsp_cache) <= AN.BSP_CACHE
    # the live payload equals a deep-copy merge (the shape the stream produced): confirmed groups unchanged
    for g in ("total", "above", "below"):
        assert live["bank"]["full"][g] is base["bank"]["full"][g]
    assert set(live["bank"]["full"]) == set(base["bank"]["full"]) | {"noncre", "cre"}


def test_page_data_drops_only_unread_arrays():
    """Memory (R-2026-12-08b I-7): the embedded JSON omits the bank Non-CRE / CRE industry rows and the Lending
    Activity rows when they are the Industries-tab rows; everything else is the payload itself."""
    from webapp import app as A
    rows = [{"name": "x"}]
    p = {"bank": {"full": {"total": {"industry": rows}, "cre": {"industry": rows, "total": 1}}},
         "provisional_cre": {}, "provisional_naics": {"views": {"industries_tab": {"rows": rows},
                                                               "lending_activity": {"table_rows": rows, "reconcile": 2}}}}
    out = A.page_data(p)
    assert out["bank"]["full"]["total"] is p["bank"]["full"]["total"] and out["bank"]["full"]["cre"] == {"total": 1}
    assert out["provisional_naics"]["views"]["lending_activity"] == {"reconcile": 2}
    assert out["provisional_naics"]["views"]["industries_tab"] is p["provisional_naics"]["views"]["industries_tab"]
    assert p["bank"]["full"]["cre"]["industry"] is rows and "table_rows" in p["provisional_naics"]["views"]["lending_activity"]
    plain = {"bank": {"full": {"total": {"industry": rows}}}}
    assert A.page_data(plain) is plain                       # kill switch: the payload itself
    html = (Path(__file__).resolve().parents[1] / "webapp" / "templates" / "dashboard.html").read_text()
    assert "NXV.lending_activity.table_rows || NXV.industries_tab.rows" in html
