"""Stream B integration: cumulative prepayment / loss by loan age on the dashboard and Compare Lenders, behind the
pending-methodology flag (settings.ENABLE_PENDING_METHODOLOGY, FBX_ENABLE_PENDING_METHODOLOGY=1).

a. settings: defaults, FBX_LOAN_AGE_SETTINGS override, unknown keys / invalid values refused;
b. flag off: the payload is the cached payload itself, and the dashboard and Compare pages are byte-for-byte what the
   fe09d16 templates render (same code path otherwise);
c. flag on: the page's payload carries loan_age = pooled_curves of its own static pool, flags correct, provisional label;
   Compare shows each lender's own values; the cached payload is untouched;
d. saved analyses and audit downloads never carry the provisional block.
"""
import json
import re
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from jinja2 import ChoiceLoader, DictLoader

from webapp import analysis as AN
from webapp import app as A
from webapp import compare as CMP
from webapp import generator_bridge as GB
from webapp import loan_age as LA
from webapp import saved as SV
from webapp import settings

from test_loan_age import SPOOL

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(A.app)
P = "20260630"
DASH = {"period": P, "name": "US Metro Bank", "state": "CA"}
CMPQ = [("period", P), ("threshold", "350000"), ("tab", "trends"),
        ("l", CMP.lender_key("CA", "58310", "US Metro Bank")), ("l", CMP.lender_key("CA", "26610", "Bank of Hope"))]


@pytest.fixture
def flag(monkeypatch):
    monkeypatch.delenv(LA.SETTINGS_ENV, raising=False)

    def set_(on):
        monkeypatch.setattr(settings, "ENABLE_PENDING_METHODOLOGY", on)
    return set_


def page_payload(text):
    m = re.search(r'<script id="payload" type="application/json">(.*?)</script>', text, re.S)
    return json.loads(m.group(1).replace("<\\/", "</"))


# ---------------------------------------------------------------- a. settings
def test_settings_defaults_and_override(monkeypatch):
    monkeypatch.delenv(LA.SETTINGS_ENV, raising=False)
    assert LA.parse_settings() == LA.SETTINGS == {"method": "weighted_observed", "include_partial": False,
                                                   "min_loans": 10, "first_vintage": None, "last_vintage": None,
                                                   "max_age": None}
    monkeypatch.setenv(LA.SETTINGS_ENV, '{"method": "simple_average", "include_partial": true, "first_vintage": 2005,'
                                        ' "min_loans": 25, "max_age": 12}')
    s = LA.parse_settings()
    assert s == {"method": "simple_average", "include_partial": True, "min_loans": 25, "first_vintage": 2005,
                 "last_vintage": None, "max_age": 12}
    assert LA.parse_settings("") == LA.SETTINGS and LA.SETTINGS["method"] == "weighted_observed"   # defaults untouched
    text = LA.settings_text(s, 2026)
    assert "Simple average" in text and "partial year 2026 counted as observed" in text and "2005" in text
    assert LA.settings_text(LA.SETTINGS, 2026) == ("Weighted by original amount; only vintages observed through the "
                                                   "end of each year; partial year excluded; all vintages; ages with "
                                                   "fewer than 10 loans flagged as small samples.")


@pytest.mark.parametrize("text, why", [
    ('{"metod": "simple_average"}', "unknown setting(s) metod"), ("not json", "not valid JSON"), ("[1]", "JSON object"),
    ('{"method": "median"}', "method must be one of"), ('{"include_partial": 1}', "true or false"),
    ('{"min_loans": true}', "min_loans"), ('{"min_loans": -1}', "min_loans"), ('{"min_loans": 2.5}', "min_loans"),
    ('{"first_vintage": "2005"}', "first_vintage"), ('{"max_age": -2}', "max_age"),
    ('{"first_vintage": 2010, "last_vintage": 2005}', "is after last_vintage")])
def test_settings_refused_with_reason(text, why):
    with pytest.raises(LA.SettingsError, match=re.escape(why)):
        LA.parse_settings(text)


def test_panel_flags_on_synthetic_pool():
    pl = LA.panel(SPOOL, LA.SETTINGS, pif_dates_from=2021)   # synthetic: treat 2020 as the "before" vintage
    assert pl["provisional"] is True and pl["label"].startswith("Provisional")
    assert pl["curves"] == LA.pooled_curves(SPOOL)
    assert [f["pif_timing_unreliable"] for f in pl["flags"]] == [True, True, True, True]   # 2020 contributes at 0..3
    assert [f["pif_timing_unreliable"] for f in LA.panel(SPOOL, LA.SETTINGS, pif_dates_from=2020)["flags"]] == [False] * 4
    assert [f["small_sample"] for f in LA.panel(SPOOL, dict(LA.SETTINGS, min_loans=6))["flags"]] == [False, False, True, True]
    assert LA.panel(None) is None and LA.panel({}) is None


# ---------------------------------------------------------------- b. flag off: unchanged output
def _fe09d16_templates():
    try:
        return {n: subprocess.run(["git", "show", f"fe09d16:webapp/templates/{n}"], cwd=ROOT, capture_output=True,
                                  check=True, text=True).stdout for n in ("dashboard.html", "compare.html")}
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git history with fe09d16 not available")


def test_flag_off_pages_identical_to_fe09d16_templates(flag, monkeypatch):
    flag(False)
    p = AN.compute(P, GB.resolve(P, "US Metro Bank", "CA"), 350000, AN.horizon(P))
    assert A.with_loan_age(p) is p and "loan_age" not in p
    new_d, new_c = client.get("/dashboard", params=DASH).text, client.get("/compare", params=CMPQ).text
    assert "la-card" not in new_d and "loanAge" not in new_d and 'id="loan-age"' not in new_c
    env = A.templates.env
    monkeypatch.setattr(env, "loader", ChoiceLoader([DictLoader(_fe09d16_templates()), env.loader]))
    env.cache.clear()
    try:
        old_d, old_c = client.get("/dashboard", params=DASH).text, client.get("/compare", params=CMPQ).text
    finally:
        env.cache.clear()
    assert new_d == old_d and new_c == old_c


# ---------------------------------------------------------------- c. flag on
def test_flag_on_dashboard_payload_equals_pooled_curves(flag):
    flag(True)
    r = client.get("/dashboard", params=DASH)
    assert r.status_code == 200 and 'id="la-card"' in r.text and "Provisional — methodology pending client confirmation" in r.text
    pay = page_payload(r.text)
    cached = AN.compute(P, GB.resolve(P, "US Metro Bank", "CA"), 350000, AN.horizon(P))
    assert "loan_age" not in cached                                     # the cached calculation is untouched
    la = pay["loan_age"]
    expect = json.loads(json.dumps(LA.pooled_curves(cached["static_pool"], **LA.SETTINGS), default=str))
    assert la["curves"] == expect and la["provisional"] is True and la["settings"] == LA.SETTINGS
    for a, f in zip(expect["ages"], la["flags"]):
        assert f["small_sample"] == (a["loans"] < 10)
        assert f["pif_timing_unreliable"] == any(v < 2005 for v in a["vintages"])
    assert {k: v for k, v in pay.items() if k != "loan_age"} == json.loads(json.dumps(cached, default=str))


def test_flag_on_settings_override_reaches_the_page(flag, monkeypatch):
    flag(True)
    monkeypatch.setenv(LA.SETTINGS_ENV, '{"method": "simple_average", "include_partial": true}')
    la = page_payload(client.get("/dashboard", params=DASH).text)["loan_age"]
    assert la["settings"]["method"] == "simple_average" and la["curves"]["include_partial"] is True
    assert "Simple average" in la["settings_text"]


def test_flag_on_compare_shows_each_lenders_own_values(flag):
    flag(True)
    r = client.get("/compare", params=CMPQ)
    assert r.status_code == 200 and 'id="loan-age"' in r.text and "Provisional — methodology pending" in r.text
    for name, cert in (("US Metro Bank", "58310"), ("Bank of Hope", "26610")):
        sp = AN.compute(P, GB.resolve(P, name, "CA", cert), 350000, AN.horizon(P))["static_pool"]
        c = LA.pooled_curves(sp)
        for a in c["ages"][:5]:
            assert CMP.fmt(a["prepay_pct"], "pct") in r.text and CMP.fmt(a["loss_pct"], "pct") in r.text
            assert f"{a['n_vintages']} vintage{'s' if a['n_vintages'] != 1 else ''} / {a['loans']:,} loans" in r.text
    data = json.loads(re.search(r'<script id="loan-age-data" type="application/json">(.*?)</script>', r.text, re.S).group(1))
    assert [l["name"] for l in data["lenders"]] == ["US Metro Bank", "Bank of Hope"]


# ---------------------------------------------------------------- d. never stored
def test_saved_analysis_and_audit_never_carry_loan_age(flag, monkeypatch, tmp_path):
    flag(True)
    monkeypatch.setattr(A, "submit_job", lambda *a, **k: {"id": "f" * 32})
    r = client.post("/analyses", data={"token": A.FORM_TOKEN, **DASH, "threshold": "350,000"}, follow_redirects=False)
    assert r.status_code == 303
    a = SV.load(r.headers["location"].rsplit("/", 1)[1])
    # top-level key only: data_quality has its own nested, unrelated "loan_age" statistics
    assert "loan_age" not in a["payload"] and "pending client confirmation" not in json.dumps(a)
    p = AN.compute(P, GB.resolve(P, "US Metro Bank", "CA"), 350000, AN.horizon(P))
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
