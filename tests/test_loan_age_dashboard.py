"""Stream B integration: cumulative prepayment / loss by loan age on the dashboard and Compare Lenders. APPROVED by
FalconBridge on 8 December 2026 (decision 2): shown while settings.APPROVED_METHODOLOGY is on (default); the kill switch
FBX_APPROVED_METHODOLOGY=0 removes it.

a. settings: approved defaults; FBX_LOAN_AGE_SETTINGS read only with the pending switch (exploratory, so labelled);
   unknown keys / invalid values refused;
b. kill switch: the payload is the cached payload itself, and the dashboard and Compare pages are byte-for-byte what
   the 6e99148 templates render (same code path otherwise);
c. approved: app.with_loan_age gives loan_age = pooled_curves of its own static pool, flags correct, approved label;
   Compare shows each lender's own values; the cached payload is untouched. Since 16 December 2026 (Static Pool
   simplification) the dashboard itself no longer shows the block;
d. saved analyses and audit downloads never carry the provisional block.
e. the two prepayment data-quality indicators (boundary V + age = 2004 vs 2005) and min_vintages suppression
   (display only: values kept in the payload, disclosed on the dashboard and per lender in Compare).
"""
import json
import re
import subprocess
from datetime import date
from pathlib import Path

import pytest
import newest_first                    # noqa: E402 - tests/newest_first.py (approved year order)
from fastapi.testclient import TestClient
from jinja2 import ChoiceLoader, DictLoader

from webapp import analysis as AN
from webapp import app as A
from webapp import compare as CMP
from webapp import generator_bridge as GB
from webapp import loan_age as LA
from webapp import saved as SV
from webapp import settings
from webapp import static_pool as SP

from test_loan_age import SPOOL, row

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(A.app)
P = "20260630"
DASH = {"period": P, "name": "US Metro Bank", "state": "CA"}
CMPQ = [("period", P), ("threshold", "350000"), ("tab", "trends"),
        ("l", CMP.lender_key("CA", "58310", "US Metro Bank")), ("l", CMP.lender_key("CA", "26610", "Bank of Hope"))]


@pytest.fixture
def flag(monkeypatch):
    monkeypatch.delenv(LA.SETTINGS_ENV, raising=False)

    def set_(on, pending=False):
        monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", on)
        monkeypatch.setattr(settings, "ENABLE_PENDING_METHODOLOGY", pending)
    return set_


def page_payload(text):
    m = re.search(r'<script id="payload" type="application/json">(.*?)</script>', text, re.S)
    return json.loads(m.group(1).replace("<\\/", "</"))


# ---------------------------------------------------------------- a. settings
def test_settings_defaults_and_override(monkeypatch):
    monkeypatch.delenv(LA.SETTINGS_ENV, raising=False)
    monkeypatch.setattr(settings, "ENABLE_PENDING_METHODOLOGY", True)
    assert LA.parse_settings() == LA.SETTINGS == {"method": "weighted_observed", "include_partial": False,
                                                   "min_loans": 10, "first_vintage": None, "last_vintage": None,
                                                   "max_age": None, "min_vintages": 5}
    monkeypatch.setenv(LA.SETTINGS_ENV, '{"method": "simple_average", "include_partial": true, "first_vintage": 2005,'
                                         ' "min_loans": 25, "max_age": 12, "min_vintages": 3}')
    s = LA.parse_settings()
    assert s == {"method": "simple_average", "include_partial": True, "min_loans": 25, "first_vintage": 2005,
                 "last_vintage": None, "max_age": 12, "min_vintages": 3}
    assert LA.parse_settings("") == LA.SETTINGS and LA.SETTINGS["method"] == "weighted_observed"   # defaults untouched
    monkeypatch.setattr(settings, "ENABLE_PENDING_METHODOLOGY", False)                 # not read: approved settings
    assert LA.parse_settings() == LA.effective_settings() == LA.SETTINGS
    text = LA.settings_text(s, 2026)
    assert "Simple average" in text and "partial year 2026 counted as observed" in text and "2005" in text
    assert LA.settings_text(LA.SETTINGS, 2026) == ("Weighted by original amount; only vintages observed through the "
                                                   "end of each year; partial year excluded; all vintages; ages with "
                                                   "fewer than 10 loans flagged as small samples; ages with fewer than 5 "
                                                   "contributing vintages not shown.")


@pytest.mark.parametrize("text, why", [
    ('{"metod": "simple_average"}', "unknown setting(s) metod"), ("not json", "not valid JSON"), ("[1]", "JSON object"),
    ('{"method": "median"}', "method must be one of"), ('{"include_partial": 1}', "true or false"),
    ('{"min_loans": true}', "min_loans"), ('{"min_loans": -1}', "min_loans"), ('{"min_loans": 2.5}', "min_loans"),
    ('{"first_vintage": "2005"}', "first_vintage"), ('{"max_age": -2}', "max_age"),
    ('{"first_vintage": 2010, "last_vintage": 2005}', "is after last_vintage"),
    ('{"min_vintages": 0}', "min_vintages must be a whole number >= 1"), ('{"min_vintages": "5"}', "min_vintages"),
    ('{"min_vintages": true}', "min_vintages"), ('{"min_vintages": 1.5}', "min_vintages")])
def test_settings_refused_with_reason(text, why):
    with pytest.raises(LA.SettingsError, match=re.escape(why)):
        LA.parse_settings(text)


def test_panel_flags_on_synthetic_pool():
    cfg = dict(LA.SETTINGS, min_vintages=1)
    pl = LA.panel(SPOOL, cfg, pif_dates_from=2021)   # synthetic: treat 2020 as the "before" vintage
    assert pl["provisional"] is True and pl["label"].startswith("Provisional — exploratory")   # min_vintages=1
    ok = LA.panel(SPOOL, LA.SETTINGS)
    assert ok["approved"] and not ok["provisional"] and ok["label"] == "Methodology confirmed by FalconBridge, 8 December 2026"
    assert pl["curves"] == LA.pooled_curves(SPOOL)
    assert [f["pre_pif_vintages"] for f in pl["flags"]] == [True, True, True, True]   # 2020 contributes at 0..3
    assert [f["pif_dated_2005"] for f in pl["flags"]] == [True, False, False, False]  # only 2020 + 0 < 2021
    assert [f["pre_pif_vintages"] for f in LA.panel(SPOOL, cfg, pif_dates_from=2020)["flags"]] == [False] * 4
    assert [f["small_sample"] for f in LA.panel(SPOOL, dict(cfg, min_loans=6))["flags"]] == [False, False, True, True]
    assert LA.panel(None) is None and LA.panel({}) is None


def test_pif_dated_2005_boundary_at_the_real_cutoff():
    """V + age = 2004: the window ends before 2005 -> understated; V + age = 2005: not."""
    rows = [row("2003-03-01", pif="2005-01-01"), row("2003-06-01"), row("2004-02-01", pif="2005-01-01"),
            row("2006-02-01"), row("2007-02-01")]
    sp = SP.compute(rows, ["X"], date(2008, 6, 30), {2003: 2, 2004: 1, 2006: 1, 2007: 1})
    pl = LA.panel(sp, dict(LA.SETTINGS, min_vintages=1))
    assert pl["pif_dates_from"] == 2005 == SP.PIF_DATES_FROM
    ages = pl["curves"]["ages"]
    assert [a["vintages"] for a in ages] == [[2003, 2004, 2006, 2007], [2003, 2004, 2006], [2003, 2004], [2003, 2004],
                                             [2003]]
    # age 1: 2003 + 1 = 2004 < 2005 -> warning; age 2: 2003 + 2 = 2005, 2004 + 2 = 2006 -> no warning
    assert [f["pif_dated_2005"] for f in pl["flags"]] == [True, True, False, False, False]
    assert [f["pre_pif_vintages"] for f in pl["flags"]] == [True] * 5
    assert [f["n_pre_pif_vintages"] for f in pl["flags"]] == [2, 2, 2, 2, 1]
    ind = pl["indicators"]
    assert ind["pre_pif_vintages"]["label"] == "Includes pre-2005 vintages"
    assert ind["pif_dated_2005"]["label"] == "Payoffs dated 2005 — understated"
    assert "cumulative total is complete but the timing of early payoffs is approximate" in ind["pre_pif_vintages"]["text"]
    assert "V + age < 2005" in ind["pif_dated_2005"]["text"] and "is understated" in ind["pif_dated_2005"]["text"]


def test_min_vintages_suppresses_display_only():
    pl = LA.panel(SPOOL, dict(LA.SETTINGS, min_vintages=2))
    assert pl["curves"] == LA.pooled_curves(SPOOL)                       # values unchanged, every age kept
    assert [f["suppressed"] for f in pl["flags"]] == [False, False, False, True] and pl["suppressed_ages"] == [3]
    assert pl["suppression_text"] == ("Age 3 not shown: fewer than 2 contributing vintages (setting). The figures are "
                                      "calculated and retained.")
    pl = LA.panel(SPOOL, LA.SETTINGS)                                     # default 5: SPOOL has at most 4 vintages
    assert pl["suppressed_ages"] == [0, 1, 2, 3] and pl["suppression_text"].startswith("Ages 0–3 not shown: fewer than 5")
    assert LA.panel(SPOOL, dict(LA.SETTINGS, min_vintages=1))["suppression_text"] is None
    assert LA.age_ranges([20, 21, 22, 30]) == "Ages 20–22 and 30"


# ---------------------------------------------------------------- b. flag off: unchanged output
def _base_templates():
    try:
        return {n: newest_first.apply(f"templates/{n}", subprocess.run(
                    ["git", "show", f"6e99148:webapp/templates/{n}"], cwd=ROOT, capture_output=True, check=True,
                    text=True).stdout) for n in ("dashboard.html", "compare.html")}   # + approved year order only
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git history with 6e99148 not available")


def test_kill_switch_pages_identical_to_6e99148_templates(flag, monkeypatch):
    flag(False)
    p = AN.compute(P, GB.resolve(P, "US Metro Bank", "CA"), 350000, AN.horizon(P))
    assert A.with_loan_age(p) is p and "loan_age" not in p
    new_d, new_c = client.get("/dashboard", params=DASH).text, client.get("/compare", params=CMPQ).text
    assert "la-card" not in new_d and "loanAge" not in new_d and 'id="loan-age"' not in new_c
    env = A.templates.env
    monkeypatch.setattr(env, "loader", ChoiceLoader([DictLoader(_base_templates()), env.loader]))
    env.cache.clear()
    try:
        old_d, old_c = client.get("/dashboard", params=DASH).text, client.get("/compare", params=CMPQ).text
    finally:
        env.cache.clear()
    # Static Pool simplification (client request 16 December 2026, every configuration): the three cards above the
    # Workbook tables and their script were removed; everything else is still byte-for-byte the 6e99148 page
    assert 'id="sp-tables"' in new_d and 'id="sp-chips"' not in new_d and 'id="sp-chips"' in old_d
    assert _without_static_pool(new_d) == _without_static_pool(old_d) and new_c == old_c


def _without_static_pool(html):
    """The page minus the Static Pool sub-tab's markup and script (the region the 16 December 2026 change rewrote)."""
    for a, b in (('<div class="sub" id="sub-staticpool">', "<!-- ============================================================ Benchmark Analysis -->"),
                 ("  const SP = P.static_pool || null;", "  // ------------------------------------------------------------ Benchmark Analysis")):
        i, j = html.index(a), html.index(b)
        html = html[:i] + html[j:]
    return html.replace("  // static pool (ChargeOffsByVintage): every figure comes from the payload; curves are the running totals computed\n"
                        "  // server-side, so nothing is calculated here. Colour follows the vintage (older = darker), never the selection.\n", "")


# ---------------------------------------------------------------- c. flag on
def test_flag_on_dashboard_payload_equals_pooled_curves(flag, monkeypatch):
    flag(True)
    from webapp import naics_exclusion as NX       # integration: isolate Stream B from the R-5 display copy (own tests)
    monkeypatch.setattr(NX, "display_payload", lambda period, sel, payload, h: payload)
    r = client.get("/dashboard", params=DASH)
    # Static Pool simplification (client request 16 December 2026): the dashboard no longer shows or derives the
    # pooled loan-age block; app.with_loan_age (the same block) still feeds Compare Lenders, checked here directly
    assert r.status_code == 200 and 'id="la-card"' not in r.text and "loanAge" not in r.text
    pay = page_payload(r.text)
    assert "loan_age" not in pay
    cached = AN.compute(P, GB.resolve(P, "US Metro Bank", "CA"), 350000, AN.horizon(P))
    assert "loan_age" not in cached                                     # the cached calculation is untouched
    la = A.with_loan_age(cached)["loan_age"]
    assert "loan_age" not in cached
    curve_cfg = {k: v for k, v in LA.SETTINGS.items() if k != "min_vintages"}
    expect = json.loads(json.dumps(LA.pooled_curves(cached["static_pool"], **curve_cfg), default=str))
    assert la["curves"] == expect and la["approved"] is True and la["settings"] == LA.SETTINGS
    for a, f in zip(expect["ages"], la["flags"]):
        assert f["small_sample"] == (a["loans"] < 10)
        assert f["pre_pif_vintages"] == any(v < 2005 for v in a["vintages"])
        assert f["pif_dated_2005"] == any(v + a["age"] < 2005 for v in a["vintages"])
        assert f["suppressed"] == (a["n_vintages"] < 5)
    sup = [a["age"] for a in expect["ages"] if a["n_vintages"] < 5]
    assert sup and la["suppressed_ages"] == sup                          # suppressed: still in the payload
    assert la["suppression_text"] == LA.suppression_text(sup, 5)
    assert {k: v for k, v in pay.items() if k != "annual_cpr"} == json.loads(json.dumps(A.page_data(cached), default=str))
    assert "loan_age" not in AN.compute(P, GB.resolve(P, "US Metro Bank", "CA"), 350000, AN.horizon(P), provisional=False)


def test_exploratory_override_reaches_the_page_only_with_pending(flag, monkeypatch):
    flag(True)
    monkeypatch.setenv(LA.SETTINGS_ENV, '{"method": "simple_average", "include_partial": true}')
    sp = lambda: AN.compute(P, GB.resolve(P, "US Metro Bank", "CA"), 350000, AN.horizon(P))   # noqa: E731
    la = A.with_loan_age(sp())["loan_age"]               # the block Compare Lenders shows (no longer on the dashboard)
    assert la["settings"] == LA.SETTINGS and la["approved"]                        # pending off: not read
    flag(True, pending=True)
    monkeypatch.setenv(LA.SETTINGS_ENV, '{"method": "simple_average", "include_partial": true}')
    la = A.with_loan_age(sp())["loan_age"]
    assert la["settings"]["method"] == "simple_average" and la["curves"]["include_partial"] is True
    assert "Simple average" in la["settings_text"] and la["label"].startswith("Provisional — exploratory")


def test_flag_on_compare_shows_each_lenders_own_values(flag):
    flag(True)
    r = client.get("/compare", params=CMPQ)
    assert r.status_code == 200 and 'id="loan-age"' in r.text and "Methodology confirmed by FalconBridge" in r.text
    for name, cert in (("US Metro Bank", "58310"), ("Bank of Hope", "26610")):
        sp = AN.compute(P, GB.resolve(P, name, "CA", cert), 350000, AN.horizon(P))["static_pool"]
        c = LA.pooled_curves(sp)
        for a in c["ages"][:5]:
            assert CMP.fmt(a["prepay_pct"], "pct") in r.text and CMP.fmt(a["loss_pct"], "pct") in r.text
            assert f"{a['n_vintages']} vintage{'s' if a['n_vintages'] != 1 else ''} / {a['loans']:,} loans" in r.text
        sup = [a for a in c["ages"] if a["n_vintages"] < 5]
        if name == "US Metro Bank":                                      # younger lender: its oldest ages suppressed
            assert sup and f"US Metro Bank: {LA.suppression_text([a['age'] for a in sup], 5)}" in r.text
            assert f"suppressed ({sup[0]['n_vintages']} vintages)" in r.text
    data = json.loads(re.search(r'<script id="loan-age-data" type="application/json">(.*?)</script>', r.text, re.S).group(1))
    assert [l["name"] for l in data["lenders"]] == ["US Metro Bank", "Bank of Hope"]
    usm = LA.pooled_curves(AN.compute(P, GB.resolve(P, "US Metro Bank", "CA", "58310"), 350000, AN.horizon(P))["static_pool"])
    assert data["lenders"][0]["prepay_pct"] == [a["prepay_pct"] if a["n_vintages"] >= 5 else None
                                                for a in usm["ages"]][:len(data["ages"])]
    assert "Payoffs dated 2005 — understated" in r.text and "Includes pre-2005 vintages" in r.text


# ---------------------------------------------------------------- d. never stored
def test_saved_analysis_and_audit_never_carry_loan_age(flag, monkeypatch, tmp_path):
    flag(True)
    monkeypatch.setattr(A, "submit_job", lambda *a, **k: {"id": "f" * 32})
    r = client.post("/analyses", data={"token": A.FORM_TOKEN, **DASH, "threshold": "350,000"}, follow_redirects=False)
    assert r.status_code == 303
    a = SV.load(r.headers["location"].rsplit("/", 1)[1])
    # top-level key only: data_quality has its own nested, unrelated "loan_age" statistics
    assert "loan_age" not in a["payload"] and "Methodology confirmed" not in json.dumps(a)
    with pytest.raises(ValueError):                                      # a live payload (CRE split) is refused
        SV.save("t", A.with_loan_age(AN.compute(P, GB.resolve(P, "US Metro Bank", "CA"), 350000, AN.horizon(P))),
                "f" * 32, "both")
    p = AN.compute(P, GB.resolve(P, "US Metro Bank", "CA"), 350000, AN.horizon(P), provisional=False)
    b = SV.save("t", A.with_loan_age(p), "f" * 32, "both")               # any other caller: stripped as well
    assert "loan_age" not in SV.load(b["id"])["payload"]
    seen = []

    def build(section, payload, *a, **k):
        seen.append(payload)
        f = tmp_path / "x.xlsx"
        f.write_bytes(b"x")
        return str(f), {"loans": 0}
    monkeypatch.setattr(A.AX, "build", build)
    assert client.get("/dashboard/audit.xlsx", params={**DASH, "section": "activity"}).status_code == 200
    assert seen and "loan_age" not in seen[0]
