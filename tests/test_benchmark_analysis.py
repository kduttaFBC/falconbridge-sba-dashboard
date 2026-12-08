"""PROVISIONAL SBA static pool section (webapp/benchmark_analysis.py, Stream C).

1. Settings: defaults, overrides from FBX_BENCHMARK_TRIANGLE_SETTINGS, unknown keys and values refused.
2. Synthetic grid: liquidation (both measures), gross charge-off % and loss severity by vintage hand-checked; triangle
   rows newest first; pre-2005 payoff-timing flags; the section equals benchmark_triangle / pooled_curves called
   directly; industry_matched vs all_sba populations.
3. Real release (US Metro Bank, 2026-06-30): flag off -> no key, and the dashboard HTML equals the fe09d16 template's
   rendering of the same payload; flag on -> the key is present, every other key unchanged; the key never reaches a
   saved analysis or an audit download.
"""
import json
import re
import subprocess
from datetime import date
from pathlib import Path

import pytest

from webapp import benchmark_analysis as BA
from webapp import benchmark_static_pool as BSP
from webapp import loan_age as LA
from webapp import static_pool as SP

ROOT = Path(__file__).resolve().parents[1]
AS_OF = date(2026, 6, 30)


def loan(fd, gross, pif="", co="", amt=0, status="EXEMPT", ind="X"):
    return {"FirstDisbursementDate": fd, "GrossApproval": str(gross), "PaidInFullDate": pif, "ChargeOffDate": co,
            "GrossChargeOffAmount": str(amt), "LoanStatus": status, "NaicsDescription": ind}


LOANS = [
    # vintage 2020, industry X: orig 500,000; charged off (orig.) 200,000; gross charge-offs 50,000
    loan("2020-02-01", 100000, co="2023-05-01", amt=40000, status="CHGOFF"),
    loan("2020-03-01", 300000, pif="2022-01-01", status="P I F"),
    loan("2020-04-01", 100000, co="2024-05-01", amt=10000, status="CHGOFF"),
    # vintage 2003, industry Y: paid in full, dated 2005 (pre-2005 payoff dating)
    loan("2003-06-01", 200000, pif="2005-03-01", status="P I F", ind="Y"),
    loan("2003-07-01", 50000, ind="Y"),
    # vintage 2022, industry Y: nothing charged off (severity n/a)
    loan("2022-01-01", 80000, ind="Y"),
    # charge-off dated after the AsOfDate: a date exception, in no cell
    loan("2021-01-01", 60000, co="2026-08-01", amt=6000, status="CHGOFF"),
]


@pytest.fixture(scope="module")
def grid():
    return BSP.grid_from_rows(LOANS, AS_OF)


# ---------------------------------------------------------------- 1. settings
def test_defaults_and_overrides():
    assert BA.effective_settings({}) == BA.SETTINGS
    assert BA.SETTINGS["population"] == "industry_matched" and BA.SETTINGS["liquidation_measure"] == "original_amount"
    assert BA.SETTINGS["loan_age_method"] == "weighted_observed" and BA.SETTINGS["loan_age_include_partial"] is False
    assert BA.SETTINGS["loan_age_min_loans"] == 10
    s = BA.effective_settings({BA.ENV_VAR: json.dumps({"population": "all_sba", "liquidation_measure":
                                                       "charge_off_amount", "loan_age_method": "simple_average",
                                                       "loan_age_include_partial": True, "loan_age_min_loans": 3,
                                                       "loan_age_first_vintage": 2005})})
    assert s["population"] == "all_sba" and s["liquidation_measure"] == "charge_off_amount"
    assert s["loan_age_method"] == "simple_average" and s["loan_age_min_loans"] == 3 and s["loan_age_first_vintage"] == 2005
    assert BA.SETTINGS["population"] == "industry_matched"           # module defaults never mutated


@pytest.mark.parametrize("text", [
    '{"populaton": "all_sba"}', '{"population": "everything"}', '{"liquidation_measure": "net"}',
    '{"loan_age_method": "median"}', '{"loan_age_include_partial": "yes"}', '{"loan_age_min_loans": -1}',
    '{"loan_age_min_loans": true}', '{"loan_age_min_loans": 2.5}', '{"loan_age_first_vintage": 1980}',
    '{"loan_age_first_vintage": 2010, "loan_age_last_vintage": 2005}', '["population"]', "not json"])
def test_refused(text):
    with pytest.raises(BA.SettingsError):
        BA.effective_settings({BA.ENV_VAR: text})


def test_refused_settings_show_an_error_and_no_figures(tmp_path):
    out = BA.build(tmp_path, ["X"], environ={BA.ENV_VAR: '{"bad": 1}'})
    assert out["provisional"] is True and out["error"].startswith("Settings refused") and "triangle" not in out


def test_flag_definition():
    src = (ROOT / "webapp" / "settings.py").read_text()
    assert 'ENABLE_PENDING_METHODOLOGY = os.environ.get("FBX_ENABLE_PENDING_METHODOLOGY","0")=="1"' in src


# ---------------------------------------------------------------- 2. synthetic grid
def test_by_vintage_hand_checked(grid):
    s = BA.section(grid, ["X", "Y"], BA.SETTINGS)
    bv = {r["year"]: r for r in s["by_vintage"]}
    r = bv[2020]
    assert r["orig_mm"] == pytest.approx(0.5) and r["orig_n"] == 3 and r["co_n"] == 2
    assert r["co_orig_mm"] == pytest.approx(0.2) and r["co_mm"] == pytest.approx(0.05)
    assert r["liq_pct"] == pytest.approx(0.4)                 # 200,000 / 500,000 (original amount)
    assert r["co_pct"] == pytest.approx(0.1)                  # 50,000 / 500,000
    assert r["severity"] == pytest.approx(0.25)               # 50,000 / 200,000
    assert r["pif_mm"] == pytest.approx(0.3) and r["pif_n"] == 1 and r["pif_cum"] == pytest.approx(0.6)
    assert bv[2022]["severity"] is None and bv[2022]["liq_pct"] == 0 and bv[2022]["co_n"] == 0
    assert bv[2021]["co_mm"] == 0 and bv[2021]["co_n"] == 0  # charge-off after the AsOfDate: date exception
    c = BA.section(grid, ["X", "Y"], dict(BA.SETTINGS, liquidation_measure="charge_off_amount"))
    assert {r["year"]: r for r in c["by_vintage"]}[2020]["liq_pct"] == pytest.approx(0.1)
    assert [r["year"] for r in s["by_vintage"]] == [2022, 2021, 2020, 2003]


def test_triangle_newest_first_and_pre2005_flags(grid):
    s = BA.section(grid, ["X", "Y"], BA.SETTINGS)
    years = [r["year"] for r in s["triangle"]]
    assert years == sorted(years, reverse=True) == [2022, 2021, 2020, 2003]
    flags = {r["year"]: r["pif_timing_unreliable"] for r in s["triangle"]}
    assert flags == {2022: False, 2021: False, 2020: False, 2003: True} and s["pif_dates_from"] == SP.PIF_DATES_FROM == 2005
    assert {r["year"]: r["pif_timing_unreliable"] for r in s["by_vintage"]}[2003] is True
    for a in s["loan_age"]["ages"]:
        has_pre = 2003 in a["vintages"]
        assert a["pre_2005_vintages"] == int(has_pre) and a["includes_pre_2005_vintages"] == has_pre
        assert a["payoffs_dated_2005_understated"] == (has_pre and 2003 + a["age"] < 2005)
    ages = s["loan_age"]["ages"]
    assert ages[0]["payoffs_dated_2005_understated"] and not ages[2]["payoffs_dated_2005_understated"]
    ind = s["loan_age"]["indicators"]
    assert ind["includes_pre_2005_vintages"]["label"] == "Includes pre-2005 vintages"
    assert ind["includes_pre_2005_vintages"]["kind"] == "info"
    assert ind["payoffs_dated_2005_understated"]["label"] == "Payoffs dated 2005 \u2014 understated"
    assert ind["payoffs_dated_2005_understated"]["kind"] == "warning"
    assert "timing of early payoffs is approximate" in ind["includes_pre_2005_vintages"]["text"]
    assert "cumulative prepayment at this age is understated" in ind["payoffs_dated_2005_understated"]["text"]


def test_understated_boundary_v_plus_age_2004_vs_2005():
    """V + age = 2004: the window ends before 2005 -> understated; V + age = 2005 -> not (only informational)."""
    g = BSP.grid_from_rows([loan("2004-03-01", 100000, pif="2005-02-01", status="P I F"),
                            loan("2006-03-01", 100000)], AS_OF)
    s = BA.section(g, ["X"], dict(BA.SETTINGS, loan_age_min_vintages=1))
    a = {x["age"]: x for x in s["loan_age"]["ages"]}
    assert a[0]["vintages"] == [2004, 2006] and a[0]["payoffs_dated_2005_understated"]          # 2004 + 0 = 2004
    assert a[0]["includes_pre_2005_vintages"]
    assert a[1]["vintages"] == [2004, 2006] and not a[1]["payoffs_dated_2005_understated"]      # 2004 + 1 = 2005
    assert a[1]["includes_pre_2005_vintages"]
    g2 = BSP.grid_from_rows([loan("2005-03-01", 100000), loan("2006-03-01", 100000)], AS_OF)
    for x in BA.section(g2, ["X"], dict(BA.SETTINGS, loan_age_min_vintages=1))["loan_age"]["ages"]:
        assert not x["includes_pre_2005_vintages"] and not x["payoffs_dated_2005_understated"]


def test_min_vintages_setting_and_suppression(grid):
    assert BA.SETTINGS["loan_age_min_vintages"] == 5
    assert BA.effective_settings({BA.ENV_VAR: '{"loan_age_min_vintages": 2}'})["loan_age_min_vintages"] == 2
    for bad in ('{"loan_age_min_vintages": 0}', '{"loan_age_min_vintages": true}', '{"loan_age_min_vintages": "5"}',
                '{"loan_age_min_vintages": 1.5}'):
        with pytest.raises(BA.SettingsError):
            BA.effective_settings({BA.ENV_VAR: bad})
    assert "fewer than 5 contributing vintages are not shown" in BA.describe(BA.SETTINGS)["pooling"]
    s1 = BA.section(grid, ["X", "Y"], dict(BA.SETTINGS, loan_age_min_vintages=1))
    s3 = BA.section(grid, ["X", "Y"], dict(BA.SETTINGS, loan_age_min_vintages=3))
    assert s3["loan_age"]["min_vintages"] == 3
    assert len(s1["loan_age"]["ages"]) == len(s3["loan_age"]["ages"])                  # nothing dropped
    for a, b in zip(s1["loan_age"]["ages"], s3["loan_age"]["ages"]):
        assert a["suppressed"] is False and b["suppressed"] == (b["n_vintages"] < 3)
        assert {k: v for k, v in a.items() if k != "suppressed"} == {k: v for k, v in b.items() if k != "suppressed"}
    assert any(b["suppressed"] for b in s3["loan_age"]["ages"]) and not all(b["suppressed"] for b in s3["loan_age"]["ages"])
    assert s1["loan_age"]["prepay_curve"] == s3["loan_age"]["prepay_curve"]               # calculation unchanged


def test_view_discloses_suppressed_ages_and_indicators():
    src = (ROOT / "webapp" / "templates" / "dashboard.html").read_text()
    assert "not shown: fewer than ${int(LA_.min_vintages)} contributing vintages (setting). The figures are calculated and retained." in src
    assert "ages.filter((a) => !a.suppressed)" in src and "tag-w" in src and "tag-i" in src


@pytest.mark.parametrize("pop", ["industry_matched", "all_sba"])
@pytest.mark.parametrize("method,partial", [("weighted_observed", False), ("simple_average", True)])
def test_section_equals_direct_calls(grid, pop, method, partial):
    st = dict(BA.SETTINGS, population=pop, loan_age_method=method, loan_age_include_partial=partial, loan_age_min_loans=2)
    s = BA.section(grid, ["X"], st)
    tri = BSP.benchmark_triangle(grid, ["X"] if pop == "industry_matched" else None)
    direct = {v["year"]: v for v in tri["vintages"]}
    assert len(s["triangle"]) == len(direct)
    for r in s["triangle"]:
        v = direct[r["year"]]
        for k in ("orig_mm", "orig_n", "loans", "pif_mm", "co_mm", "pif_cum", "co_cum", "co_total_mm"):
            assert r[k] == v[k], k
        assert r["pif_n_total"] == sum(v["pif_n"]) and r["co_n_total"] == sum(v["co_n"])
    pc = LA.pooled_curves(tri, method=method, include_partial=partial, min_loans=2)
    la = s["loan_age"]
    assert la["prepay_curve"] == pc["prepay_curve"] and la["loss_curve"] == pc["loss_curve"]
    for a, b in zip(la["ages"], pc["ages"]):
        assert {k: a[k] for k in b} == b and a["suppressed"] == (a["n_vintages"] < 5)
    assert s["provisional"] is True and s["settings"] == st and s["population"]["kind"] == pop
    if pop == "industry_matched":
        assert s["population"]["industries"] == 1 and s["population"]["loans"] == 4          # X: 2020 x3, 2021 x1
    else:
        assert s["population"]["industries"] == 2 and s["population"]["loans"] == len(LOANS)


def test_horizon_note_and_strip(grid):
    assert BA.section(grid, ["X"], BA.SETTINGS)["horizon_note"] is None
    assert BA.section(grid, ["X"], BA.SETTINGS, horizon_filtered=True)["horizon_note"].startswith("Full history only")
    p = {"a": 1, BA.PAYLOAD_KEY: {"x": 1}}
    assert BA.strip(p) == {"a": 1} and BA.PAYLOAD_KEY in p
    q = {"a": 1}
    assert BA.strip(q) is q


# ---------------------------------------------------------------- 3. real release, dashboard, saved, audit
SEL = ("20260630", "US Metro Bank", "CA")


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    from webapp import analysis as AN, generator_bridge as GB, settings
    sel = GB.resolve(SEL[0], SEL[1], SEL[2], None, None)
    t = GB.GC.BENCHMARK_STANDARD_MIN
    saved_flag = settings.ENABLE_PENDING_METHODOLOGY
    try:
        settings.ENABLE_PENDING_METHODOLOGY = False
        AN._result_cache.clear(); AN._cre_cache.clear()
        off = AN.compute(SEL[0], sel, t)
        settings.ENABLE_PENDING_METHODOLOGY = True
        AN._result_cache.clear(); AN._cre_cache.clear()
        on = AN.compute(SEL[0], sel, t)
        on_confirmed = AN.compute(SEL[0], sel, t, provisional=False)
    finally:
        settings.ENABLE_PENDING_METHODOLOGY = saved_flag
        AN._result_cache.clear(); AN._cre_cache.clear()
    return {"sel": sel, "t": t, "off": off, "on": on, "on_confirmed": on_confirmed}


def test_flag_off_no_key_flag_on_other_keys_unchanged(real):
    off, on = real["off"], real["on"]
    assert BA.PAYLOAD_KEY not in off
    sec = on[BA.PAYLOAD_KEY]
    assert sec["provisional"] is True and "error" not in sec
    # integration (Streams B-D merged): the flag also adds Stream D's provisional bank CRE split to the live payload,
    # so the invariant is checked on the confirmed payload: identical to flag off, without this section
    assert json.dumps(real["on_confirmed"], default=str) == json.dumps(off, default=str)
    assert BA.PAYLOAD_KEY not in real["on_confirmed"]
    assert len(json.dumps(sec)) < 150_000
    from webapp import analysis as AN, generator_bridge as GB
    g = BSP.release_grid(GB.periods()[SEL[0]], progress=lambda *_: None)
    labels = [r["name"] for r in off["bank"]["full"]["total"]["industry"]]
    direct = BSP.benchmark_triangle(g, labels)
    assert [r["year"] for r in sec["triangle"]] == sorted((v["year"] for v in direct["vintages"]), reverse=True)
    assert sec["loan_age"]["prepay_curve"] == LA.pooled_curves(direct)["prepay_curve"]
    assert AN.CALC_VERSION.startswith("dashboard-1.4 ")


def _render(source, payload):
    from webapp import app as A
    from starlette.requests import Request
    req = Request({"type": "http", "method": "GET", "path": "/dashboard", "headers": [], "query_string": b"",
                   "server": ("testserver", 80), "scheme": "http", "root_path": "", "app": A.app})
    ctx = dict(request=req, payload=payload, data=json.dumps(payload, default=str), view="both", tab="benchmark",
               threshold_error=None, saved=None, horizon_error=None, horizon_kinds=[], form={
                   "period": SEL[0], "name": SEL[1], "state": SEL[2], "cert": "", "loc": [], "threshold": "150,000",
                   "horizon": "full", "hstart": "", "hend": ""}, query="", token=A.FORM_TOKEN, version=A.GB.GENERATOR_VERSION)
    env = A.templates.env
    return env.from_string(source).render(**ctx) if source is not None else env.get_template("dashboard.html").render(**ctx)


def test_dashboard_html_flag_off_equals_fe09d16_template(real):
    try:
        base = subprocess.run(["git", "show", "1034234:webapp/templates/dashboard.html"], cwd=ROOT, check=True,
                              capture_output=True, text=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git history of fe09d16 not available")
    from webapp import app as A
    env = A.templates.env
    orig_loader = env.loader
    assert _render(None, real["off"]) == _render(base, real["off"])
    html_on = _render(None, real["on"])
    assert 'id="bsp-card"' in html_on and "SBA static pool (provisional)" in html_on
    assert "Provisional &mdash; methodology pending client confirmation" in html_on
    assert 'id="bsp-card"' not in _render(None, real["off"]) and "bspPanel" not in _render(None, real["off"])
    assert env.loader is orig_loader


def test_saved_analysis_and_audit_never_hold_the_section(real, monkeypatch):
    from webapp import app as A, saved as SV
    a = SV.save("local", real["on"], "job0", "both")
    stored = json.loads((SV.DIR / a["id"] / "analysis.json").read_text())
    assert BA.PAYLOAD_KEY not in stored["payload"] and BA.PAYLOAD_KEY not in json.dumps(stored)
    assert BA.PAYLOAD_KEY in real["on"]                        # the live payload is not changed
    seen = {}

    def fake_build(section, payload, *a, **k):
        seen["payload"] = payload
        raise RuntimeError("stop")
    monkeypatch.setattr(A.AX, "build", fake_build)
    with pytest.raises(Exception):
        A._audit_response("local", SEL[0], real["sel"], "vintages", real["on"], None, real["t"], "test", "dashboard")
    assert "payload" in seen and BA.PAYLOAD_KEY not in seen["payload"]
